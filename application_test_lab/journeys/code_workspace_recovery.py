"""Visible recovery acceptance in the real, isolated Screph Code window.

Fixtures enter at CodegenWorkspaceChangePresenter.present, NOT at an LLM turn.
After that boundary, Changes selection and History/Undo use visible controls.
"""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QRegion, QTextOption
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QListWidget, QMenu

from .base import PrerequisiteUnavailable
from .code_recovery_fixtures import CASES, CRLF_TEXT, fingerprint, prepare_case, tool_call


def _click(widget, *, pos=None) -> None:
    if not widget.isVisible() or not widget.isEnabled():
        raise AssertionError(f"Required control is not visible/enabled: {widget.objectName()}")
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton,
                     pos=pos if pos is not None else widget.rect().center())


def _screenshot(ex, widget, name: str) -> str | None:
    if not ex.parameters.get("screenshots", True):
        return None
    path = ex.output / (name + ".png")
    if not widget.grab().save(str(path)):
        raise RuntimeError("Could not save recovery acceptance screenshot")
    ex.final_evidence.setdefault("window_screenshots", []).append(str(path))
    return str(path)


def _wrapped_label_geometry(label) -> dict:
    """Prove full native-label visibility, not just presence in a text buffer."""
    contents = label.contentsRect()
    required_height = label.heightForWidth(label.width())
    return {
        "object_name": label.objectName(),
        "width": label.width(), "height": label.height(),
        "required_height": required_height,
        "word_wrap": label.wordWrap(),
        "plain_text": label.textFormat() == Qt.TextFormat.PlainText,
        "visible": label.isVisible(),
        "contents_fully_visible": not contents.isEmpty() and QRegion(contents).subtracted(label.visibleRegion()).isEmpty(),
        "text_fits_height": 0 <= required_height <= label.height(),
        "accessible_name": label.accessibleName(),
    }


def _wrapped_summary_geometry(view) -> dict:
    viewport = view.viewport()
    size = view.document().size()
    return {
        "object_name": view.objectName(),
        "width": view.width(), "height": view.height(),
        "viewport_width": viewport.width(), "viewport_height": viewport.height(),
        "document_width": size.width(), "document_height": size.height(),
        "word_wrap": view.wordWrapMode() == QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere,
        "plain_text": not view.acceptRichText(), "visible": view.isVisible(),
        "contents_fully_visible": not viewport.rect().isEmpty()
            and QRegion(viewport.rect()).subtracted(viewport.visibleRegion()).isEmpty(),
        "text_fits_height": size.height() <= viewport.height(),
        "no_horizontal_scroll": view.horizontalScrollBar().maximum() == 0,
    }


def _edit_menu(widget):
    actions = {name: next(action for action in widget.workspace_commands
                         if action.button is getattr(widget, name))
               for name in ("undo_btn", "history_btn")}
    menu = next(menu for menu in widget.workspace_menu_bar.findChildren(QMenu)
                if actions["undo_btn"] in menu.actions())
    return menu, actions


def _open_menu(widget, menu) -> None:
    bar = widget.workspace_menu_bar
    _click(bar, pos=bar.actionGeometry(menu.menuAction()).center())


def _inspect_history(ex, window, menu, action) -> dict:
    """Operate the existing modal dialog inside its own nested event loop.

    A scoped timer handles the known dialog before the Lab's 400-ms guard.
    Nothing is injected into the dialog/list; all rows come from EditHistory.
    """
    result = {}
    timer = QTimer(window)
    timer.setInterval(10)
    attempts = {"count": 0}

    def inspect():
        attempts["count"] += 1
        dialog = window.findChild(QDialog, "codegenEditHistoryDialog")
        if dialog is None or not dialog.isVisible():
            if attempts["count"] > 25:
                timer.stop()
                result["error"] = "History dialog did not become visible"
            return
        timer.stop()
        try:
            rows = dialog.findChild(QListWidget, "codegenEditHistoryList")
            if rows is None or rows.count() != 1:
                raise AssertionError("History must contain only the continuous CRLF control")
            item = rows.item(0)
            _click(rows.viewport(), pos=rows.visualItemRect(item).center())
            if rows.currentRow() != 0 or "crlf-control.py" not in item.text():
                raise AssertionError("The actual History row is not the CRLF fixture")
            result.update(row_count=rows.count(), row_text=item.text(),
                          screenshot=_screenshot(ex, dialog, "code-recovery-history"))
        except Exception as error:
            result["error"] = str(error)
        finally:
            QTest.keyClick(dialog, Qt.Key.Key_Escape)

    timer.timeout.connect(inspect)
    timer.start()
    try:
        _click(menu, pos=menu.actionGeometry(action).center())
    finally:
        timer.stop()
        timer.deleteLater()
    if result.get("error") or result.get("row_count") != 1:
        raise AssertionError(result.get("error", "History was not inspected through its visible action"))
    return result


def code_workspace_recovery(ex):
    from ide_interaction.codegen.agent_core.workspace_tools import WorkspaceToolService
    from ide_interaction.codegen.editor_host.monaco_widget import inspect_monaco_widget_prerequisites
    from ide_interaction.codegen.gui.codegen_window import CodegenWindow
    from ide_interaction.codegen.local_state_service import get_codegen_local_state_path
    from ide_interaction.codegen.workspace_entry import open_codegen_workspace_file

    ex.final_evidence["qualification"] = {
        "boundary": "WorkspaceToolService -> WorkspaceChangeJournal -> CodegenWorkspaceChangePresenter.present",
        "ui_path": "visible output-footer/Changes row/menu History/menu Undo",
        "model_dispatch": "not_requested", "llm_turn_transport_cancel_e2e": False,
        "core_rollback": "direct request journal call, not transport cancellation",
        "screenshots_are_visual_review_inputs": True,
    }
    if QApplication.platformName() != "windows":
        raise PrerequisiteUnavailable("code.workspace-recovery requires --platform windows and real Monaco")
    config = os.environ.get("SCREPH_CONFIG_DIR", "")
    if (not config or not hasattr(ex.context, "model_budget")
            or QApplication.instance().property("screph.test_mode") is not True):
        raise PrerequisiteUnavailable("A managed Application Test Lab child with isolated SCREPH_CONFIG_DIR is required")
    state_path = Path(get_codegen_local_state_path())
    if not state_path.resolve().is_relative_to(Path(config).resolve()):
        raise PrerequisiteUnavailable("Code local state is outside the managed configuration root")
    if any(isinstance(window, CodegenWindow) for window in QApplication.topLevelWidgets()):
        raise PrerequisiteUnavailable("An existing Screph Code window is present; no foreign window will be reused or closed")
    prerequisites = inspect_monaco_widget_prerequisites()
    if not prerequisites.ready_for_runtime:
        raise PrerequisiteUnavailable(
            f"Local Monaco prerequisites unavailable: qtwebengine={prerequisites.qtwebengine.available}, "
            f"index={prerequisites.index_path}, assets_ready={prerequisites.runtime_assets_ready}")

    workspace = ex.output / "workspace"
    workspace.mkdir()
    source = workspace / "acceptance.py"
    tool_call(WorkspaceToolService(workspace_root=workspace), command="create", path=source.name,
              file_text="# Disposable recovery acceptance; no model or program execution.\n")
    ex.final_evidence.update(workspace=str(workspace), cases=[])
    ex.capture_local_state(state_path)
    # Capture a partially constructed owned window too, if the public entry fails.
    before_windows = set(QApplication.topLevelWidgets())
    try:
        window = open_codegen_workspace_file(workspace, source,
                                            settings_manager=ex.selector.settings_manager)
    except Exception:
        created = [item for item in QApplication.topLevelWidgets()
                   if item not in before_windows and isinstance(item, CodegenWindow)]
        if len(created) == 1:
            ex.own_window(created[0])
        raise
    ex.own_window(window)
    widget = window.codegen_widget
    host = widget.editor_session_controller.host
    window.resize(1440, 900)
    window.show()
    window.raise_()
    window.activateWindow()
    yield ex.wait(lambda: bool(host.bridge.is_ready and host.bridge.applied_configuration),
                  "Real Monaco accepted its configuration", 30)
    yield ex.wait(lambda: widget.editor_session_controller.is_bound_to_path(source),
                  "The public entrypoint opened the disposable file", 15)
    ex.check("Fresh Code history is empty", 0, len(widget._history.entries),
             matches=not widget._history.entries)

    for case in CASES:
        payload, data = prepare_case(workspace, case)
        ex.final_evidence["cases"].append(data)
        # Deliberate qualification boundary: same presenter used by the normal
        # completed/failed result consumer. No worker/LLM result is fabricated.
        widget._workspace_change_presenter.present(payload)
        widget._update_generate_button()  # Completion's normal command-state refresh.
        yield ex.settle()
        dock = window.runtime_console_dock
        changes_index = widget._tools_changes_index
        footer_action = dock.output_actions[changes_index]
        footer_button = dock.footer.widgetForAction(footer_action)
        if dock.isHidden() or widget.workspace_tools_tabs.currentIndex() != changes_index:
            _click(footer_button)
        yield ex.wait(lambda: dock.isVisible() and widget.changes_list.isVisible(),
                      "Visible footer opens Changes", 5)
        controller = widget.materials_controller
        material_id = next(identity for identity in controller._change_ids()
                           if controller.state.materials[identity].get("request_id") == data["request_id"])
        row = controller._change_ids().index(material_id)
        item = widget.changes_list.item(row)
        widget.changes_list.scrollToItem(item)
        yield ex.settle()
        _click(widget.changes_list.viewport(), pos=widget.changes_list.visualItemRect(item).center())
        yield ex.wait(lambda: controller.selected_change_id() == material_id,
                      "Pointer selected the actual recovery row", 5)
        material = controller.state.materials[material_id]
        expected_status = {"rollback-conflict": "rollback_conflict",
                           "completed-conflict": "history_conflict", "crlf-control": "applied"}[case]
        preview = widget.change_preview.toPlainText()
        header_geometry = _wrapped_summary_geometry(widget.changes_summary)
        data.update(visible_header=widget.changes_summary.toPlainText(), header_geometry=header_geometry)
        ex.check(case + ": header fits without diff scrolling", True, header_geometry,
                 matches=all(header_geometry[key] for key in (
                     "word_wrap", "plain_text", "visible", "contents_fully_visible", "text_fits_height",
                     "no_horizontal_scroll")))
        data.update(status=material["change_status"], recovery_reason=material.get("recovery_reason", ""),
                    visible_preview=preview, changes_row=row, history_count=len(widget._history.entries))
        ex.check(case + ": production status", expected_status, data["status"],
                 matches=data["status"] == expected_status)
        ex.check(case + ": visible preview", True, bool(preview), matches=bool(preview))
        if case != "crlf-control":
            reason = controller.recovery_description(material)
            reason_geometry = _wrapped_label_geometry(widget.change_recovery_label)
            data.update(visible_reason=widget.change_recovery_label.text(), reason_geometry=reason_geometry)
            ex.check(case + ": entire reason is readable above scrollable diff", True, reason_geometry,
                     matches=all(reason_geometry[key] for key in (
                         "word_wrap", "plain_text", "visible", "contents_fully_visible", "text_fits_height")))
            ex.check(case + ": translated reason is rendered", "history_discontinuous",
                     data["recovery_reason"], matches=data["recovery_reason"] == "history_discontinuous"
                     and bool(reason) and reason == widget.change_recovery_label.text())
            ex.check(case + ": cannot become an undoable History entry", 0, len(widget._history.entries),
                     matches=not widget._history.entries)
            expected_bytes = b"agent = 2\nuser = 1\n"
            ex.check(case + ": external bytes preserved", True, Path(data["path"]).read_bytes() == expected_bytes,
                     matches=Path(data["path"]).read_bytes() == expected_bytes)
            chat = widget.chat_view.toPlainText()
            success_text = widget.tr("Откат Screph Code выполнен: файлов={count}.").format(count=1)
            data["successful_file_rollback_notice_absent"] = success_text not in chat
            ex.check(case + ": no successful file rollback notice", True, success_text not in chat,
                     matches=success_text not in chat)
        data["window_screenshot"] = _screenshot(ex, window, "code-recovery-" + case)
        menu, actions = _edit_menu(widget)
        _open_menu(widget, menu)
        yield ex.wait(menu.isVisible, "Visible agent-edits menu is open", 5)
        can_undo = case == "crlf-control"
        enabled = {name: action.isEnabled() for name, action in actions.items()}
        data["visible_menu_enabled"] = enabled
        ex.check(case + ": visible History and Undo availability", can_undo, enabled,
                 matches=all(value == can_undo for value in enabled.values()))
        data["menu_screenshot"] = _screenshot(ex, menu, "code-recovery-menu-" + case)
        if not can_undo:
            QTest.keyClick(menu, Qt.Key.Key_Escape)
            continue
        data["history_dialog"] = _inspect_history(ex, window, menu, actions["history_btn"])
        yield ex.settle()
        _open_menu(widget, menu)
        yield ex.wait(menu.isVisible, "Reopen visible menu for real Undo", 5)
        _click(menu, pos=menu.actionGeometry(actions["undo_btn"]).center())
        yield ex.wait(lambda: not widget._history.can_undo(), "UI Undo consumed the control History entry", 5)
        restored = Path(data["path"]).read_bytes()
        data["after_ui_undo"] = fingerprint(Path(data["path"]))
        ex.check("CRLF restored by visible UI Undo", data["expected_restored_sha256"],
                 data["after_ui_undo"]["sha256"], matches=restored == CRLF_TEXT.encode("utf-8"))
        yield ex.wait(lambda: bool(host.snapshot() and host.snapshot().file_path
                                  and Path(host.snapshot().file_path) == Path(data["path"])),
                      "Monaco displays the UI-restored control", 10)
        yield ex.settle()
        data["after_undo_screenshot"] = _screenshot(ex, window, "code-recovery-crlf-after-undo")
    ex.check("No agent work was requested", False, widget._tasks.any_running(),
             matches=not widget._tasks.any_running())
    ex.final_evidence["assertions_completed"] = True
    # Execution owner closes this window and restores local-state before result emission.
