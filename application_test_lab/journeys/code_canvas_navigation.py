"""Live Selector-to-Code navigation using the production adapter and Monaco."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QAbstractButton, QComboBox

from .base import PrerequisiteUnavailable


SOURCE_TEXT = '''def use_selected_object():
    first_reference = "linked object"
    second_reference = "linked object"
    return first_reference, second_reference
'''


def _history_evidence(history) -> dict:
    def point_value(point):
        if point.object_ref is not None:
            return {"object": point.object_ref.to_dict()}
        if point.anchor is not None:
            return {
                "anchor": {
                    "path": point.anchor.path,
                    "range": (
                        point.anchor.range.start_line,
                        point.anchor.range.start_column,
                        point.anchor.range.end_line,
                        point.anchor.range.end_column,
                    ),
                }
            }
        return {}

    return {
        "position": history.position,
        "points": [point_value(point) for point in history.points],
    }


def _close_window(window) -> None:
    if window is None:
        return
    try:
        window.close()
    except RuntimeError:
        pass


def _anchor_for(text: str, occurrence: int):
    """Return the UTF-16 range of one exact fixture reference."""
    from ide_interaction.codegen.navigation.contracts import CodeAnchor, SourceRange, text_digest

    fragment = '"linked object"'
    start = -1
    for _ in range(occurrence + 1):
        start = text.index(fragment, start + 1)
    end = start + len(fragment)

    def position(offset: int) -> tuple[int, int]:
        prefix = text[:offset]
        return (
            prefix.count("\n") + 1,
            len(prefix.rsplit("\n", 1)[-1].encode("utf-16-le")) // 2 + 1,
        )

    return CodeAnchor(
        "main.py",
        SourceRange(*position(start), *position(end)),
        text_digest(text),
        fragment,
    )


def _write_links(root: Path, ref) -> None:
    from ide_interaction.codegen.navigation.contracts import CodeLink
    from ide_interaction.codegen.navigation.manual_links import save_manual_link

    for occurrence in (0, 1):
        save_manual_link(
            root,
            CodeLink(
                ref,
                _anchor_for(SOURCE_TEXT, occurrence),
                "reference",
                "manual",
            ),
        )


def code_canvas_navigation(ex):
    """Exercise object list, exact code reveal, dirty buffer and reverse Canvas jump."""
    from ide_interaction.codegen.editor_host.monaco_widget import (
        inspect_monaco_widget_prerequisites,
    )
    from ide_interaction.codegen.navigation.contracts import ObjectRef
    from ide_interaction.codegen.workspace_entry import open_codegen_object
    from screen_selector.selector.application.code_navigation import SelectorNavigationAdapter

    if QApplication.platformName() != "windows":
        raise PrerequisiteUnavailable(
            "code.canvas-navigation requires the real Windows Qt/Monaco surface"
        )
    if not inspect_monaco_widget_prerequisites().ready_for_runtime:
        raise PrerequisiteUnavailable(
            "Prepared local QtWebEngine and Monaco assets are required"
        )

    selector = ex.selector
    canvas = ex.canvas
    project = ex.output / "selector-project.json"
    # Publish a file-backed source before the pointer gesture.  A memory QImage
    # gets a canonical artifact on first save; creating before that transition
    # would correctly make source-affinity reject the later reverse jump.
    if not canvas.save_project(str(project), project_name="Code navigation"):
        raise RuntimeError("The live Selector project could not be saved for navigation")
    # Create the fixture through the production palette and pointer route.
    # CanvasScene.add is appropriate for generic graph fixtures, but it
    # bypasses ElementController's source-affinity publication required by a
    # real Code-to-Canvas return navigation.
    from application_test_lab.canvas.creation import choose_combo

    ex.scene.tool("select")
    intent = selector.findChild(QComboBox, "ToolsPanelCreationIntentCombo")
    rectangle = selector.findChild(QAbstractButton, "ToolsPanelShapeButton_rect")
    if intent is None or rectangle is None:
        raise RuntimeError("The production Selector element-creation controls are unavailable")
    choose_combo(intent, "element")
    QTest.mouseClick(rectangle, Qt.MouseButton.LeftButton)
    existing_elements = set(canvas.elements_map)
    ex.scene.press(110, 90)
    ex.scene.move(310, 220, held=True)
    ex.scene.release(310, 220)
    created = set(canvas.elements_map).difference(existing_elements)
    if len(created) != 1:
        raise RuntimeError("The production Selector gesture did not create exactly one element")
    target = ex.scene.subject("ordinary", next(iter(created)))
    canvas.elements_map[target.id].name = "Navigation target"
    # Persist the produced frame through the same public entry.  It keeps
    # current_project_file_path published for the Selector navigation adapter.
    if not canvas.save_project(str(project), project_name="Code navigation"):
        raise RuntimeError("The live Selector project could not be saved for navigation")
    yield ex.settle()

    adapter = getattr(selector, "selector_navigation_adapter", None)
    if not isinstance(adapter, SelectorNavigationAdapter):
        raise RuntimeError("The production Selector navigation adapter is unavailable")
    if adapter.current_project_path() != project.resolve():
        raise RuntimeError("The public Canvas save did not publish the navigation project")
    element = canvas.elements_map[target.id]
    catalog = adapter.catalog()
    ref = ObjectRef(catalog.project_id, "element", str(element.uuid_val))
    if ref.key not in {node.key for node in catalog.nodes}:
        raise RuntimeError("The production Selector catalog omitted the saved element")

    workspace = ex.output / "code-workspace"
    workspace.mkdir()
    source = workspace / "main.py"
    source.write_text(SOURCE_TEXT, encoding="utf-8")
    _write_links(workspace, ref)

    window = open_codegen_object(
        workspace,
        ref,
        project_json=project,
        navigation_adapter=adapter,
        settings_manager=selector.settings_manager,
    )
    if not hasattr(window, "codegen_widget"):
        raise RuntimeError("Selector-to-Code navigation was routed to an external session")
    ex.defer(_close_window, window)
    window.resize(1280, 860)
    window.show()
    window.raise_()
    window.activateWindow()
    widget = window.codegen_widget
    controller = widget.code_navigation_controller
    host = widget.editor_session_controller.host
    dialog = controller.dialog
    acknowledgements = []
    host.qt_bridge.event_received.connect(
        lambda event: acknowledgements.append(dict(event.payload))
        if event.kind == "rangeRevealed"
        else None
    )

    yield ex.wait(
        lambda: bool(host.bridge.is_ready and host.bridge.applied_configuration),
        "Monaco accepted its configuration",
        30,
    )
    yield ex.wait(
        lambda: controller.index is not None and dialog.isVisible(),
        "The production Selector object opened the code-locations dialog",
        30,
    )
    yield ex.wait(
        lambda: dialog.model.rowCount() == 2,
        "The code-locations dialog lists both exact fixture links",
        15,
    )
    ex.check(
        "Objects tab is selected by the public Selector-to-Code entrypoint",
        "objects",
        (
            "objects"
            if widget.project_tabs.currentWidget() is widget.objects_panel
            else widget.project_tabs.currentWidget().objectName()
        ),
        matches=widget.project_tabs.currentWidget() is widget.objects_panel,
    )
    ex.check(
        "The popup retains both exact source locations",
        2,
        dialog.model.rowCount(),
        matches=dialog.model.rowCount() == 2,
    )
    ex.check(
        "The popup describes the fixture source path",
        "main.py",
        [dialog.model.index(row, 1).data() for row in range(dialog.model.rowCount())],
        matches=all(dialog.model.index(row, 1).data() == "main.py" for row in range(dialog.model.rowCount())),
    )

    first = dialog.model.index(0, 0)
    dialog.table.setCurrentIndex(first)
    QTest.mouseClick(dialog.open_code_button, Qt.MouseButton.LeftButton)
    yield ex.wait(
        lambda: controller._pending_reveal is not None or bool(acknowledgements),
        "The code-locations action requested the selected exact range",
        10,
    )
    yield ex.wait(
        lambda: bool(acknowledgements) and controller._pending_reveal is None,
        "Monaco acknowledged the exact code range reveal",
        20,
    )
    snapshot = widget.editor_session_controller.active_snapshot()
    ex.check(
        "Monaco opened the linked fixture document",
        str(source.resolve()),
        str(Path(snapshot.file_path).resolve()) if snapshot and snapshot.file_path else "",
        matches=bool(snapshot and snapshot.file_path and Path(snapshot.file_path).resolve() == source.resolve()),
    )
    ex.check(
        "Monaco acknowledgement succeeded",
        True,
        acknowledgements[-1].get("success"),
        matches=acknowledgements[-1].get("success") is True,
    )

    dirty_text = snapshot.current_text + "# dirty buffer survives reverse navigation\n"
    dirty = widget.editor_session_controller.set_text(
        dirty_text,
        file_path=source,
        clean=False,
    )
    ex.check(
        "The linked document remains dirty before reverse navigation",
        True,
        dirty.dirty,
        matches=dirty.dirty,
    )

    target_live = next(
        (
            candidate
            for candidate in canvas.elements_map.values()
            if str(getattr(candidate, "uuid_val", "")) == ref.object_id
        ),
        None,
    )
    ex.final_evidence["history_before_back"] = _history_evidence(controller.history)
    ex.final_evidence["reverse_binding_before"] = {
        "action_enabled": widget.navigation_back_action.isEnabled(),
        "target_id": str(target.id),
        "target_uuid": ref.object_id,
        "live_uuid": str(getattr(target_live, "uuid_val", "")),
        "expected_source": str(
            (getattr(target_live, "properties", {}) or {}).get(
                "geometry_source_revision", ""
            )
        ),
        "current_source": str(canvas.geometry_source_revision_token() or ""),
    }
    widget.navigation_back_action.trigger()
    yield ex.settle(0.6)
    selected_id = str(getattr(canvas.selection_subject, "id", ""))
    ex.final_evidence.update(
        history_after_back=_history_evidence(controller.history),
        reverse_binding_after={
            "selected_id": selected_id,
            "status": controller.panel.status_label.text(),
            "target_visible": canvas.is_element_visible(str(target.id)),
            "current_source": str(canvas.geometry_source_revision_token() or ""),
        },
    )
    ex.check(
        "Navigation history reveals the originating Selector element",
        str(target.id),
        selected_id,
        matches=selected_id == str(target.id),
    )
    after_reverse = widget.editor_session_controller.active_snapshot()
    ex.check(
        "Reverse history selects the live Canvas element through the production adapter",
        str(target.id),
        str(getattr(canvas.selection_subject, "id", "")),
        matches=str(getattr(canvas.selection_subject, "id", "")) == str(target.id),
    )
    ex.check(
        "Reverse Canvas navigation preserves the dirty Monaco buffer",
        dirty_text,
        after_reverse.current_text if after_reverse else "",
        matches=bool(after_reverse and after_reverse.dirty and after_reverse.current_text == dirty_text),
    )
    ex.check(
        "Forward history is available after the reverse Canvas jump",
        True,
        widget.navigation_forward_action.isEnabled(),
        matches=widget.navigation_forward_action.isEnabled(),
    )
    ex.final_evidence.update(
        selector_project=str(project),
        workspace=str(workspace),
        source=str(source),
        object_ref=ref.to_dict(),
        location_count=dialog.model.rowCount(),
        reveal_acknowledgement=acknowledgements[-1],
        dirty_document_id=after_reverse.document_id if after_reverse else "",
        canvas_selection=str(getattr(canvas.selection_subject, "id", "")),
        model_dispatch="not_requested",
    )
    # This journey deliberately dirties its own fixture document. Save it
    # through the editor before the deferred window close, so the close guard
    # cannot leave a modal decision in the following journey.
    current = widget.editor_session_controller.active_snapshot()
    if current is None or not current.file_path or Path(current.file_path).resolve() != source.resolve():
        raise RuntimeError("The dirty document no longer belongs to the Code navigation fixture")
    saved = []
    widget.editor_session_controller.save(done=saved.append)
    yield ex.wait(lambda: bool(saved), "Fixture Code document save completed", 30)
    clean = widget.editor_session_controller.active_snapshot()
    fixture_saved = bool(saved[0] and clean is not None and not clean.dirty
                         and source.read_text(encoding="utf-8") == dirty_text)
    ex.check(
        "The fixture document is clean before closing Code",
        True,
        fixture_saved,
        matches=fixture_saved,
    )
    window.close()
    yield ex.wait(lambda: not window.isVisible(), "The fixture Code window closed", 20)
