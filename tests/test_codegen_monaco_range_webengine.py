"""Exercise exact range navigation through the built Monaco/WebChannel bridge."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time

from tests.built_editor import needs_built_editor


@needs_built_editor
def test_monaco_range_navigation_reveals_unicode_and_emits_bound_inline_request():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--probe"],
        cwd=root,
        env={
            **os.environ,
            "QT_QPA_PLATFORM": "offscreen",
            "QTWEBENGINE_CHROMIUM_FLAGS": "--disable-gpu",
            "PYTHONFAULTHANDLER": "1",
            "PYTHONUNBUFFERED": "1",
        },
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=55,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout.strip().splitlines()[-1]) == {
        "domain_request_bound": True,
        "inline_domain_request_bound": True,
        "inline_links_cleared_on_edit": True,
        "range_revealed": True,
        "unicode_range_selected": True,
    }


def _probe() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from ide_interaction.codegen.editor_documents import DocumentStore
    from ide_interaction.codegen.editor_host import monaco_host
    from ide_interaction.codegen.editor_host.monaco_widget import MonacoEditorWidget

    app = QApplication([])
    monaco_host.build_python_lsp_provider = lambda: None
    editor = MonacoEditorWidget()
    editor.view.resize(800, 600)
    editor.view.show()
    store = DocumentStore()
    host = monaco_host.MonacoEditorHost(editor=editor, document_store=store)
    events = []
    errors = []
    host.qt_bridge.event_received.connect(events.append)
    host.qt_bridge.event_error.connect(errors.append)

    def wait_for(predicate):
        deadline = time.monotonic() + 15
        while not predicate():
            app.processEvents()
            if time.monotonic() > deadline:
                raise AssertionError(f"Monaco did not deliver the expected event: {errors}")
            time.sleep(0.01)

    def javascript(script):
        result = []
        expression = script.strip().rstrip(";")
        editor.view.page().runJavaScript(f"JSON.stringify(({expression}))", 0, result.append)
        wait_for(lambda: bool(result))
        assert result[0], f"JavaScript probe did not return JSON: {expression}"
        return json.loads(result[0])

    try:
        host.initialize()
        wait_for(lambda: host.bridge.is_ready)
        first = host.set_text("alpha\r\nкириллица 😀", file_path="first.py", clean=False)
        second = host.set_text("other", file_path="second.py", clean=True)
        wait_for(lambda: any(event.kind == "snapshot"
                             and event.payload.get("documentId") == second.document_id
                             for event in events))
        frontend = javascript(
            "(() => { const record = window.screphMonacoBridge.state.documents.get("
            f"{json.dumps(first.document_id)}); return record ? {{generation: record.document.generation, "
            "documentVersion: record.document.documentVersion, version: record.document.version, "
            "uri: record.document.uri, modelUri: record.model.uri.toString()} : "
            "{missing: Array.from(window.screphMonacoBridge.state.documents.keys())}; })()"
        )
        assert "missing" not in frontend, frontend
        assert frontend["generation"] == 2
        assert frontend["documentVersion"] == 1
        assert frontend["version"] == 2
        assert frontend["uri"] == frontend["modelUri"]
        current = store.document_snapshot(first.document_id)
        host.set_navigation_links(
            first.document_id,
            [{"line": 2, "column": 11, "title": "Canvas · Region", "tooltip": "Region"}],
            expected_version=current.version,
        )
        request_id = host.reveal_range(
            first.document_id,
            2,
            11,
            2,
            13,
            expected_version=current.version,
        )
        wait_for(
            lambda: any(
                event.kind == "rangeRevealed"
                and event.payload.get("requestId") == request_id
                for event in events
            )
        )
        revealed = next(
            event
            for event in events
            if event.kind == "rangeRevealed" and event.payload.get("requestId") == request_id
        )
        assert revealed.payload["success"] is True, revealed.payload
        assert store.snapshot().document_id == first.document_id
        assert store.snapshot().selection.selected_text == "😀"

        navigation_state = {"value": None}

        def inline_links_published():
            navigation_state["value"] = javascript(
                "(() => { const record = window.screphMonacoBridge.state.documents.get("
                f"{json.dumps(first.document_id)}); return record ? {{links: record.navigationLinks || null, "
                "document: record.document} : null; })()"
            )
            return navigation_state["value"] and len(navigation_state["value"]["links"] or []) == 1

        try:
            wait_for(inline_links_published)
        except AssertionError as error:
            raise AssertionError(f"Inline navigation links were not published: {navigation_state['value']!r}") from error
        def visible_lens():
            return javascript("""(() => {
                const node = Array.from(document.querySelectorAll('.codelens-decoration a'))
                    .find((value) => value.textContent === 'Canvas · Region');
                if (!node) return false;
                for (let parent = node; parent; parent = parent.parentElement) {
                    const style = getComputedStyle(parent);
                    if (style.display === 'none' || style.visibility !== 'visible' || Number(style.opacity) === 0)
                        return false;
                }
                const rect = node.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0 && rect.top >= 0 && rect.bottom <= innerHeight;
            })()""")
        wait_for(visible_lens)
        # Let Qt receive the completed Chromium compositor frame for the visual
        # artifact; interaction assertions below use the actual rendered link.
        QTest.qWait(150)
        screenshot_path = Path(__file__).resolve().parents[1] / ".tmp" / "inline-navigation-monaco.png"
        screenshot_path.parent.mkdir(parents=True, exist_ok=True)
        assert editor.view.grab().save(str(screenshot_path))

        inline_events_before_stale_click = len(
            [event for event in events if event.kind == "domainNavigationRequested"]
        )
        javascript(
            "(() => { const record = window.screphMonacoBridge.state.documents.get("
            f"{json.dumps(first.document_id)}); const link = record.navigationLinks[0]; "
            "window.screphMonacoBridge.state.editor.getAction('screph.showLinkedObjects').run({"
            "inline: true, documentId: record.document.documentId, uri: record.document.uri, "
            "generation: record.document.generation, version: record.document.version, "
            "documentVersion: record.document.documentVersion + 1, line: link.line, column: link.column}); return true; })();"
        )
        assert len([event for event in events if event.kind == "domainNavigationRequested"]) == inline_events_before_stale_click

        lens_center = javascript("""(() => {
            const node = Array.from(document.querySelectorAll('.codelens-decoration a'))
                .find((value) => value.textContent === 'Canvas · Region');
            const rect = node.getBoundingClientRect();
            return [rect.x + rect.width / 2, rect.y + rect.height / 2];
        })()""")
        # Monaco activates CodeLens from editor.onMouseDown, not DOM click().
        QTest.mouseClick(editor.view.focusProxy() or editor.view, Qt.MouseButton.LeftButton,
                         pos=QPoint(round(lens_center[0]), round(lens_center[1])))
        wait_for(
            lambda: any(
                event.kind == "domainNavigationRequested"
                and event.payload.get("inline") is True
                for event in events
            )
        )
        inline = next(
            event
            for event in events
            if event.kind == "domainNavigationRequested" and event.payload.get("inline") is True
        )
        assert inline.payload["documentId"] == first.document_id
        assert inline.payload["line"] == 2
        assert inline.payload["column"] == 11

        editor.view.page().runJavaScript(
            "window.screphMonacoBridge.state.editor.setPosition({lineNumber: 2, column: 11});"
            "window.screphMonacoBridge.state.editor.getAction("
            "'screph.showLinkedObjects').run();"
        )
        wait_for(
            lambda: any(
                event.kind == "domainNavigationRequested"
                and event.payload.get("inline") is not True
                for event in events
            )
        )
        domain = next(
            event
            for event in events
            if event.kind == "domainNavigationRequested" and event.payload.get("inline") is not True
        )
        assert domain.payload["documentId"] == first.document_id
        assert domain.payload["uri"].lower().replace("%3a", ":") == first.uri.lower()
        assert domain.payload["generation"] == 2
        assert domain.payload["documentVersion"] == current.version
        assert domain.payload["line"] == 2
        assert domain.payload["column"] == 11
        editor.view.page().runJavaScript(
            "window.screphMonacoBridge.state.documents.get("
            f"{json.dumps(first.document_id)}).model.setValue('changed');"
        )
        wait_for(lambda: store.document_snapshot(first.document_id).current_text == "changed")
        assert javascript(
            "window.screphMonacoBridge.state.documents.get("
            f"{json.dumps(first.document_id)}).navigationLinks.length"
        ) == 0
        assert not errors
        print(
            json.dumps(
                {
                    "domain_request_bound": True,
                    "inline_domain_request_bound": True,
                    "inline_links_cleared_on_edit": True,
                    "range_revealed": True,
                    "unicode_range_selected": True,
                }
            ),
            flush=True,
        )
    finally:
        host.close_language_services()
        editor.close()
        editor.view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()


if __name__ == "__main__":
    _probe()
