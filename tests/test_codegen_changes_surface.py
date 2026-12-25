from pathlib import Path

import pytest

from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QListWidget,
    QPushButton,
    QTextEdit,
    QWidget,
)

from ide_interaction.codegen.gui.materials_controller import (
    CodegenMaterialsController,
    MaterialsPorts,
    MaterialsView,
)
from ide_interaction.codegen.gui.workspace_change_presenter import (
    CodegenWorkspaceChangePresenter,
)
from ide_interaction.codegen.gui.edit_history import EditHistory


pytestmark = pytest.mark.usefixtures("qt_application")


class _DummyMaterialsWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.materials_list = QListWidget(self)
        self.material_preview = QTextEdit(self)
        self.material_open_in_code_btn = QPushButton(self)
        self.material_delete_btn = QPushButton(self)
        self.changes_list = QListWidget(self)
        from ide_interaction.codegen.gui.ui_generation_tab import (
            _create_change_recovery_label, _ChangesSummaryView, create_text_display,
        )
        self.change_preview = create_text_display(self)
        self.change_preview.setReadOnly(True)
        self.change_recovery_label = _create_change_recovery_label(self)
        self.change_open_in_code_btn = QPushButton(self)
        self.change_copy_diff_btn = QPushButton(self)
        self.changes_summary = _ChangesSummaryView(self)
        self.saved_state_calls = 0
        self.last_revealed_tab = ""
        self.controller = CodegenMaterialsController(
            parent=self,
            translate=lambda text: text,
            view=MaterialsView(
                materials_list=self.materials_list,
                material_preview=self.material_preview,
                material_open_button=self.material_open_in_code_btn,
                material_delete_button=self.material_delete_btn,
                changes_list=self.changes_list,
                change_preview=self.change_preview,
                change_recovery_label=self.change_recovery_label,
                change_open_button=self.change_open_in_code_btn,
                change_copy_button=self.change_copy_diff_btn,
                changes_summary=self.changes_summary,
            ),
            ports=MaterialsPorts(
                get_project_json=lambda: None,
                get_output_dir=lambda: None,
                get_current_file=lambda: None,
                get_guide_paths=lambda: (),
                show_editor_diff=lambda **_kwargs: None,
                set_editor_text=lambda *_args, **_kwargs: None,
                clear_current_file=lambda: None,
                set_current_file_display=lambda *_args, **_kwargs: None,
                show_code_tab=lambda: None,
                show_changes_tab=self._show_changes_tab,
                save_state=self._save_project_state,
            ),
        )

    def _save_project_state(self):
        self.saved_state_calls += 1

    def _show_changes_tab(self) -> None:
        self.last_revealed_tab = "changes"


def test_changes_surface_splits_regular_materials_from_changes(qt_application):
    widget = _DummyMaterialsWidget()
    controller = widget.controller
    controller.initialize()

    assert widget.materials_list.count() == 0
    assert widget.changes_list.count() == 0
    assert widget.change_open_in_code_btn.isEnabled() is False
    assert widget.change_copy_diff_btn.isEnabled() is False
    assert widget.changes_summary.toPlainText() == "Выберите изменение для просмотра."

    controller.add(title="Notes", kind="text", text="hello material")
    controller.add_change(
        title="main.py",
        before_text="print('before')\n",
        after_text="print('after')\n",
        file_path=Path("main.py"),
        change_status="preview",
        change_source="build",
    )

    assert widget.materials_list.count() == 1
    assert widget.materials_list.item(0).text() == "Notes"
    assert widget.material_preview.toPlainText() == "hello material"
    assert widget.changes_list.count() == 1
    assert "main.py" in widget.changes_list.item(0).text()
    assert "proposed" in widget.changes_list.item(0).text()
    assert "+1" in widget.changes_list.item(0).text()
    assert "-1" in widget.changes_list.item(0).text()
    preview_text = widget.change_preview.toPlainText()
    assert "-print('before')" in preview_text
    assert "+print('after')" in preview_text
    assert "main.py" not in preview_text  # Metadata no longer widens the diff document.
    assert "main.py" in widget.changes_summary.toPlainText()
    assert "builder" in widget.changes_summary.toPlainText()
    assert "lines: 1 -> 1" in widget.changes_summary.toPlainText()
    assert "+1 -1" in widget.changes_summary.toPlainText()
    assert widget.saved_state_calls == 2

    widget.deleteLater()
    qt_application.processEvents()


def test_begin_draft_material_no_longer_forces_materials_tab(qt_application):
    widget = _DummyMaterialsWidget()
    controller = widget.controller
    controller.initialize()

    controller.begin_draft(kind="chat", op="chat")

    assert widget.last_revealed_tab == ""
    assert controller.state.draft_id
    assert widget.materials_list.count() == 1

    widget.deleteLater()
    qt_application.processEvents()


def test_change_entry_update_refreshes_row_title_and_diff(qt_application):
    widget = _DummyMaterialsWidget()
    controller = widget.controller
    controller.initialize()

    material_id = controller.add_change(
        title="script.py",
        before_text="x = 1\n",
        after_text="x = 2\n",
        file_path=Path("script.py"),
        change_status="preview",
        change_source="review_changes",
    )

    controller.update_change(
        material_id,
        after_text="x = 3\n",
        change_status="applied",
        reveal=True,
    )

    assert widget.last_revealed_tab == "changes"
    assert widget.changes_list.count() == 1
    assert "applied" in widget.changes_list.item(0).text()
    assert "+1" in widget.changes_list.item(0).text()
    assert "+x = 3" in widget.change_preview.toPlainText()
    assert "applied" in widget.changes_summary.toPlainText()
    assert "review" in widget.changes_summary.toPlainText()
    assert widget.saved_state_calls == 2

    widget.deleteLater()
    qt_application.processEvents()


def test_copy_selected_change_diff_puts_patch_on_clipboard(qt_application):
    widget = _DummyMaterialsWidget()
    controller = widget.controller
    controller.initialize()

    controller.add_change(
        title="copy_me.py",
        before_text="a = 1\n",
        after_text="a = 2\n",
        file_path=Path("copy_me.py"),
        change_status="preview",
        change_source="review_changes",
    )

    controller.copy_selected_change_diff()

    assert "-a = 1" in QApplication.clipboard().text()
    assert "+a = 2" in QApplication.clipboard().text()

    widget.deleteLater()
    qt_application.processEvents()


def test_material_kinds_use_canonical_values_without_legacy_remapping(qt_application):
    widget = _DummyMaterialsWidget()
    controller = widget.controller
    controller.initialize()

    material_id = controller.add(
        title="Runtime tail",
        kind="run_result",
        text="state=finished",
        op="run_result",
    )
    material = controller.state.materials[material_id]

    assert material["kind"] == "run_result"
    assert material["op"] == "run_result"

    legacy_id = controller.add(
        title="Unmapped legacy value",
        kind="runtime",
        text="legacy",
        op="runtime_terminal",
    )
    legacy = controller.state.materials[legacy_id]

    assert legacy["kind"] == "runtime"
    assert legacy["op"] == "runtime_terminal"

    widget.deleteLater()
    qt_application.processEvents()


class _DummyBuilderChangeRecorder:
    def __init__(self):
        self._history = EditHistory()
        self.change_calls = []
        self.chat_calls = []
        self.saved_state_calls = 0
        self.presenter = CodegenWorkspaceChangePresenter(
            translate=lambda text: text,
            add_change_entry=self._add_change_entry,
            record_edit=self._history.record_edit,
            save_state=self._save_project_state,
            append_chat=self._append_chat,
        )

    def tr(self, text):
        return text

    def _add_change_entry(self, **kwargs):
        self.change_calls.append(dict(kwargs))
        return f"change-{len(self.change_calls)}"

    def _append_chat(self, role, text):
        self.chat_calls.append((role, text))

    def _save_project_state(self):
        self.saved_state_calls += 1


def test_builder_direct_writes_are_recorded_in_changes_and_history():
    recorder = _DummyBuilderChangeRecorder()

    recorder.presenter.present(
        {
            "request_id": "req-1",
            "workspace_changes": [
                {
                    "path": "C:/workspace/main.py",
                    "before_exists": True,
                    "before_text": "before\n",
                    "after_exists": True,
                    "after_text": "after\n",
                    "change_kind": "updated",
                    "change_status": "applied",
                },
                {
                    "path": "C:/workspace/conflict.py",
                    "before_exists": True,
                    "before_text": "old\n",
                    "after_exists": True,
                    "after_text": "builder\n",
                    "change_kind": "updated",
                    "change_status": "rollback_conflict",
                    "recovery_error": "changed outside request",
                },
            ],
        }
    )

    assert len(recorder.change_calls) == 2
    assert recorder.change_calls[0]["change_status"] == "applied"
    assert recorder.change_calls[1]["reveal"] is True
    assert recorder.change_calls[1]["recovery_error"] == "changed outside request"
    assert len(recorder._history.entries) == 1
    assert recorder._history.entries[0]["request_id"] == "req-1"
    assert recorder._history.entries[0]["source"] == "builder_agent"
    assert recorder.saved_state_calls == 1
    assert any(role == "Changes" for role, _text in recorder.chat_calls)
    assert any(role == "Error" for role, _text in recorder.chat_calls)


def test_explorer_receipt_survives_persistence_without_becoming_a_text_edit(qtbot, tmp_path):
    from types import SimpleNamespace
    from ide_interaction.codegen.editor_documents.file_operations import FileOperationResult, WorkspaceFileOperations
    from ide_interaction.codegen.gui.codegen_widget import CodegenWidget
    from ide_interaction.codegen.gui.shell_services import CodegenProjectStateStore

    widget = _DummyMaterialsWidget()
    qtbot.addWidget(widget)
    widget.controller.initialize()
    harness = SimpleNamespace(materials_controller=widget.controller, tr=lambda text: text)
    source = tmp_path / "folder"
    source.mkdir()
    plan = WorkspaceFileOperations().prepare(tmp_path, "trash", source)
    result = FileOperationResult(plan, True)
    CodegenWidget._on_explorer_operation_completed(harness, result)
    state = CodegenProjectStateStore()
    project = tmp_path / "project.json"
    assert state.save(project_json=project, output_dir=tmp_path, chat_messages=[],
                      materials=widget.controller.persisted_materials())
    persisted = state.load(project).materials
    widget.controller.restore(persisted)

    assert len(persisted) == 1 and persisted[0]["file_operation"] == result.as_receipt()
    assert persisted[0]["file_operation"]["recovery"] == "system_trash"
    assert not persisted[0].get("before_text") and not persisted[0].get("after_text")
    assert widget.materials_list.count() == 0 and widget.changes_list.count() == 1
    assert "корзину" in widget.change_preview.toPlainText()
    assert str(source) in widget.change_preview.toPlainText()
    assert "lines:" not in widget.changes_summary.toPlainText()
    assert not widget.change_open_in_code_btn.isEnabled()
    assert widget.change_copy_diff_btn.isEnabled()
    widget.controller.copy_selected_change_diff()
    assert QApplication.clipboard().text() == persisted[0]["text"]


@pytest.mark.parametrize("case", ["rollback-conflict", "completed-conflict"])
def test_recovery_reason_is_typed_localized_and_retranslated(qt_application, tmp_path, case):
    from PySide6.QtCore import QCoreApplication, QTranslator
    from application_test_lab.journeys.code_recovery_fixtures import prepare_case

    class DiagnosticTranslator(QTranslator):
        def isEmpty(self):
            return False

        def translate(self, context, source, disambiguation=None, n=-1):
            if context == "CodegenMaterialsController":
                return "TRANSLATED: " + source
            return ""

    workspace = tmp_path / "fixture"
    workspace.mkdir()
    payload, _ = prepare_case(workspace, case)
    raw_detail = "file-id=17 <diagnostic> & original detail"
    payload["workspace_changes"][0]["recovery_error"] = raw_detail
    widget = _DummyMaterialsWidget()
    controller = widget.controller
    controller.initialize()
    history = EditHistory()
    presenter = CodegenWorkspaceChangePresenter(
        translate=lambda text: text, add_change_entry=controller.add_change,
        record_edit=history.record_edit, save_state=lambda: None,
        append_chat=lambda *_args: None,
    )
    translator = DiagnosticTranslator()
    try:
        presenter.present(payload)
        selected = controller.selected_change_id()
        assert selected is not None
        material = controller.state.materials[selected]
        assert material["recovery_reason"] == "history_discontinuous"
        assert material["recovery_error"] == raw_detail
        original = widget.change_recovery_label.text() + "\n" + widget.change_preview.toPlainText()
        assert "Между правками агента" in original
        assert raw_detail in original
        assert "File history is discontinuous" not in original
        assert not history.can_undo()
        assert QCoreApplication.installTranslator(translator)
        # This is the render-time hook called by CodegenWidget.retranslate_ui.
        controller.retranslate_ui()
        translated = widget.change_recovery_label.text() + "\n" + widget.change_preview.toPlainText()
        assert "TRANSLATED: Между правками агента" in translated
        assert "TRANSLATED: Технические подробности:" in translated
        assert raw_detail in translated
        assert controller.selected_change_id() == selected
        assert material["recovery_reason"] == "history_discontinuous"
        persisted = controller.persisted_materials()
        controller.restore(persisted)
        assert controller.persisted_materials() == persisted
        assert "TRANSLATED: Между правками агента" in widget.change_recovery_label.text()
        QCoreApplication.removeTranslator(translator)
        controller.retranslate_ui()
        assert "TRANSLATED:" not in widget.change_recovery_label.text()
        assert "TRANSLATED:" not in widget.change_preview.toPlainText()
        assert "Между правками агента" in widget.change_recovery_label.text()
    finally:
        QCoreApplication.removeTranslator(translator)
        widget.deleteLater()
        qt_application.processEvents()


def test_unknown_recovery_reason_preserves_details_without_matching_english(qt_application):
    widget = _DummyMaterialsWidget()
    try:
        raw = "File history is discontinuous; user-defined diagnostic <x> & data"
        controller = widget.controller
        assert controller.recovery_description({"recovery_reason": "future_reason", "recovery_error": raw}) == raw
        assert controller.recovery_description({"recovery_error": raw}) == raw
        assert controller.recovery_description({"recovery_reason": "history_discontinuous"}).startswith(
            "Между правками агента"
        )
    finally:
        widget.deleteLater()
        qt_application.processEvents()


def test_codegen_language_change_reaches_materials_render_hook(monkeypatch):
    # Check the real owner's hook without constructing a second Monaco harness.
    from types import SimpleNamespace
    from ide_interaction.codegen.gui import codegen_widget

    calls = []
    monkeypatch.setattr(codegen_widget, "retranslate_generation_tab", lambda _widget: None)
    owner = SimpleNamespace(
        _chat=SimpleNamespace(retranslate_view=lambda _view: None),
        chat_view=object(),
        materials_controller=SimpleNamespace(retranslate_ui=lambda: calls.append("materials")),
        editor_session_controller=SimpleNamespace(refresh_tabs=lambda: calls.append("editor-tabs")),
        _refresh_codegen_chat_model_picker=lambda **_kwargs: None,
        _update_generate_button=lambda: None,
    )
    codegen_widget.CodegenWidget.retranslate_ui(owner)
    assert calls == ["editor-tabs", "materials"]


@pytest.mark.parametrize("width", [680, 440])
@pytest.mark.parametrize("status", ["history_conflict", "rollback_conflict"])
def test_long_path_and_scrolled_diff_cannot_clip_recovery_reason(qtbot, width, status):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QSplitter, QVBoxLayout
    from application_test_lab.journeys.code_workspace_recovery import _wrapped_label_geometry, _wrapped_summary_geometry

    # Mount the actual Materials widgets and production label/text-view factories,
    # not another application/Monaco harness. No live acceptance screenshot here.
    widget = _DummyMaterialsWidget()
    qtbot.addWidget(widget)
    widget.setFont(QFont("Segoe UI", 10))
    layout = QVBoxLayout(widget)
    layout.addWidget(widget.change_recovery_label)
    layout.addWidget(widget.changes_summary)
    splitter = QSplitter(Qt.Orientation.Horizontal, widget)
    splitter.setChildrenCollapsible(False)
    splitter.addWidget(widget.changes_list)
    splitter.addWidget(widget.change_preview)
    splitter.setSizes([220, 460])
    layout.addWidget(splitter, 1)
    widget.resize(width, 340)
    widget.show()
    controller = widget.controller
    controller.initialize()
    long_path = "C:/Users/someone/projects/packing-lines/.cache/agent-review-long-session/" + (
        "long-workspace-component-" * 7 + "/journeys/5b3fbe59/workspace/completed-conflict.py"
    )
    raw_details = "file-id=17 <original> & " + "technical-token-" * 100
    identity = controller.add_change(
        title="Screph Code: updated — completed-conflict.py", file_path=long_path,
        before_text="before = " + "x" * 500, after_text="after = " + "y" * 500,
        change_status=status, change_source="builder_agent",
        recovery_reason="history_discontinuous", recovery_error=raw_details,
    )
    label = widget.change_recovery_label
    reason = controller.recovery_description({"recovery_reason": "history_discontinuous"})
    qtbot.waitUntil(lambda: label.isVisible() and label.height() >= label.heightForWidth(label.width())
                   and widget.changes_summary.horizontalScrollBar().maximum() == 0)
    qtbot.wait(30)  # Finish native document/layout notifications before measuring.
    assert widget.width() == width  # Content did not silently enlarge the test window.
    assert widget.devicePixelRatioF() == widget.windowHandle().screen().devicePixelRatio()
    assert label.text() == reason and reason.endswith("заблокированы.")
    assert label.accessibleName() == reason
    assert label.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByKeyboard
    assert label.heightForWidth(label.width()) > label.fontMetrics().lineSpacing()
    geometry = _wrapped_label_geometry(label)
    assert all(geometry[key] for key in (
        "word_wrap", "plain_text", "visible", "contents_fully_visible", "text_fits_height"
    )), geometry
    header = _wrapped_summary_geometry(widget.changes_summary)
    assert all(header[key] for key in (
        "word_wrap", "plain_text", "visible", "contents_fully_visible", "no_horizontal_scroll"
    )), header
    if width == 680:
        assert header["text_fits_height"], header
    else:
        # A narrow/short panel may scroll metadata vertically, never the reason.
        # This is the native text viewer's overflow, not clipped/lost path data.
        assert header["text_fits_height"] or widget.changes_summary.verticalScrollBar().maximum() > 0
    assert widget.height() == 340
    assert widget.changes_summary.horizontalScrollBar().maximum() == 0
    assert str(Path(long_path)) in widget.changes_summary.toPlainText()
    assert " | " in widget.changes_summary.toPlainText()
    assert reason not in widget.change_preview.toPlainText()
    assert raw_details in widget.change_preview.toPlainText()
    assert str(Path(long_path)) not in widget.change_preview.toPlainText()
    scroll = widget.change_preview.horizontalScrollBar()
    qtbot.waitUntil(lambda: scroll.maximum() > 0)
    geometry_before = _wrapped_label_geometry(label)
    scroll.setValue(scroll.maximum())
    qtbot.wait(20)
    assert _wrapped_label_geometry(label) == geometry_before
    assert controller.selected_change_id() == identity
    # Native text must stay selectable with no elision or injected break characters.
    label.setSelection(0, len(reason))
    assert label.selectedText() == reason
    controller.retranslate_ui()
    qtbot.waitUntil(lambda: label.height() >= label.heightForWidth(label.width()))
    assert controller.selected_change_id() == identity
    assert controller.state.materials[identity]["recovery_error"] == raw_details
    controller.add_change(title="Control", file_path="control.py", before_text="1", after_text="2",
                          change_status="applied", change_source="builder_agent")
    assert label.isHidden() and label.text() == "" and label.accessibleName() == ""
    widget.changes_list.setCurrentRow(controller._change_ids().index(identity))
    assert label.text() == reason and label.isVisible()
    controller.restore([])
    assert label.isHidden() and not label.text()
