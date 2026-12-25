from pathlib import Path
from types import SimpleNamespace
import os
import pytest

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTextEdit,
    QWidget,
)

from ide_interaction.codegen.gui.codegen_widget import CodegenWidget
from ui_common.combobox import combo_item_enabled
from ide_interaction.codegen.gui.chat_attachment_controller import (
    ChatAttachmentController,
)
from ide_interaction.codegen.gui.ui_generation_tab import (
    create_primary_code_editor,
    create_text_display,
    editor_widget_for_layout,
    setup_generation_tab,
)


_APP = QApplication.instance() or QApplication([])


@pytest.fixture
def display_font():
    previous = _APP.font()
    # Windows offscreen Qt has no system fonts. Geometry needs the actual UI font.
    if os.name == "nt" and _APP.platformName() == "offscreen":
        if "Segoe UI" not in QFontDatabase.families():
            font_path = Path(os.environ["WINDIR"]) / "Fonts" / "segoeui.ttf"
            assert QFontDatabase.addApplicationFont(str(font_path)) >= 0
        _APP.setFont(QFont("Segoe UI", 9))
    yield
    _APP.setFont(previous)


class _FakeMonacoEditor:
    def __init__(self, parent=None):
        self._widget = QWidget(parent)
        self._widget.setMinimumWidth(0)
        self._widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)

    def widget(self):
        return self._widget

    def dispatch_command(self, command):
        return None

    def close(self):
        self._widget.deleteLater()


class _DummySignal:
    def connect(self, *_args, **_kwargs):
        return None


class _DummyExplorerWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.file_open_requested = _DummySignal()
        self.root_path = None

    def set_root_path(self, path):
        self.root_path = Path(path)


class _DummyCodegenWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.settings_manager = SimpleNamespace(
            get_setting=lambda key, default=None, **kwargs: default,
            set_setting=lambda key, value: True,
        )
    def toggle_terminal_panel(self):
        pass
    def new_terminal(self):
        pass
    def __getattr__(self, name):
        if name.startswith("_"):
            return lambda *args, **kwargs: None
        raise AttributeError(name)


class _DummyCodegenActionsWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.chat_attachments_bar = QWidget(self)
        self.chat_attachments_layout = QHBoxLayout(self.chat_attachments_bar)
        self.chat_attachment_controller = ChatAttachmentController(
            parent=self,
            bar=self.chat_attachments_bar,
            layout=self.chat_attachments_layout,
            translate=lambda text: text,
            set_status=lambda *args, **kwargs: None,
        )


def test_create_text_display_uses_horizontal_scroll_for_long_lines():
    editor = create_text_display()

    assert editor.lineWrapMode() == editor.LineWrapMode.NoWrap
    assert (
        editor.horizontalScrollBarPolicy().name
        == "ScrollBarAsNeeded"
    )
    assert editor.minimumWidth() == 0
    assert editor.sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Ignored


def test_create_primary_code_editor_returns_monaco_wrapper(monkeypatch):
    monkeypatch.setattr(
        "ide_interaction.codegen.gui.ui_generation_tab._create_primary_monaco_editor",
        lambda parent=None: _FakeMonacoEditor(parent),
    )

    editor = create_primary_code_editor()

    assert isinstance(editor, _FakeMonacoEditor)
    assert editor_widget_for_layout(editor) is editor.widget()
    assert callable(getattr(editor, "dispatch_command", None))


def test_workspace_layout_uses_existing_workspace_for_explorer(monkeypatch, qtbot, tmp_path):
    monkeypatch.setattr("ide_interaction.codegen.gui.ui_generation_tab._create_primary_monaco_editor",
                        lambda parent=None: _FakeMonacoEditor(parent))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    widget = _DummyCodegenWidget()
    root = QWidget()
    qtbot.addWidget(root)
    qtbot.addWidget(widget)

    setup_generation_tab(widget, root, workspace_root=workspace)

    assert widget.file_explorer.root_path() == workspace.resolve()
    assert widget.file_explorer._view.rootIndex().isValid()
    assert Path(widget.file_explorer._model.filePath(widget.file_explorer._view.rootIndex())) == workspace


@pytest.mark.parametrize("width", [1100, 1440])
def test_workspace_balances_default_panels_with_long_folder_name(
    monkeypatch, qtbot, display_font, tmp_path, width,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(
        "ide_interaction.codegen.gui.ui_generation_tab._create_primary_monaco_editor",
        lambda parent=None: _FakeMonacoEditor(parent),
    )
    workspace = tmp_path / ("plugin_authoring_workspace_" * 4)
    workspace.mkdir()
    widget = _DummyCodegenWidget()
    root = QWidget()
    qtbot.addWidget(root)
    qtbot.addWidget(widget)
    setup_generation_tab(widget, root, workspace_root=workspace)
    root.resize(width, 800)
    root.show()
    _APP.processEvents()

    explorer, editor, chat = widget._main_splitter.sizes()
    assert root.width() == width
    assert 160 <= explorer <= 250
    assert chat >= (500 if width == 1440 else 350)
    assert editor >= (600 if width == 1440 else 400)
    assert widget.file_explorer._title.toolTip() == str(workspace.resolve())


def test_workspace_keeps_editor_visible_with_compact_navigation(monkeypatch, qtbot, display_font):
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QDockWidget
    monkeypatch.setattr("ide_interaction.codegen.gui.explorer.FileExplorerWidget", _DummyExplorerWidget)
    monkeypatch.setattr("ide_interaction.codegen.gui.ui_generation_tab._create_primary_monaco_editor",
                        lambda parent=None: _FakeMonacoEditor(parent))
    widget = _DummyCodegenWidget()
    root = QWidget()
    qtbot.addWidget(root)
    qtbot.addWidget(widget)
    setup_generation_tab(widget, root, workspace_root=Path.cwd())
    dock = QDockWidget(widget.workspace_center_host)
    dock.setWidget(widget.workspace_tools_tabs)
    widget.workspace_center_host.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
    root.resize(1100, 740)
    root.show()
    _APP.processEvents()
    assert root.width() == 1100
    assert widget._main_splitter.count() == 3
    assert widget.code_panel.isVisible()
    dock_left = dock.mapTo(root, QPoint(0, 0)).x()
    dock_right = dock_left + dock.width()
    project_right = widget.project_panel.mapTo(root, QPoint(widget.project_panel.width(), 0)).x()
    chat_left = widget.agent_panel.mapTo(root, QPoint(0, 0)).x()
    assert project_right <= dock_left < dock_right <= chat_left
    assert widget.project_panel.height() > widget.code_panel.height()
    assert widget.agent_panel.height() > widget.code_panel.height()
    assert widget.document_tabs.tabsClosable()
    assert widget.chat_view.lineWrapMode() == QTextEdit.LineWrapMode.WidgetWidth
    assert widget.workspace_tools_tabs.indexOf(widget.runtime_console_panel) == 0
    widget.workspace_tools_tabs.setCurrentIndex(widget._tools_changes_index)
    assert widget.code_panel.isVisible()
    assert widget.code_panel.width() >= 300
    assert widget.chat_input.width() >= 250
    assert widget.codegen_chat_engine_label.text() == "Движок"
    assert widget.agent_tool_policy_combo.currentData() == "full"
    assert widget.agent_terminal_approval_checkbox.isChecked()
    from ide_interaction.codegen.gui.chat_panel import sync_handoff_access
    sync_handoff_access(widget, True)
    assert widget.agent_tool_policy_combo.currentData() == "full"
    assert widget.agent_terminal_approval_checkbox.isChecked()
    assert combo_item_enabled(
        widget.agent_tool_policy_combo, widget.agent_tool_policy_combo.findData("full")
    )
    sync_handoff_access(widget, False)
    assert widget.agent_tool_policy_combo.currentData() == "full"
    assert widget.agent_terminal_approval_checkbox.isChecked()
    # Temporary handoff restrictions must not regrant a revoked permission,
    # including repeated notifications or a new user choice while restricted.
    widget.agent_terminal_approval_checkbox.setChecked(False)
    sync_handoff_access(widget, True)
    sync_handoff_access(widget, True)
    sync_handoff_access(widget, False)
    assert widget.agent_tool_policy_combo.currentData() == "full"
    assert not widget.agent_terminal_approval_checkbox.isChecked()
    sync_handoff_access(widget, True)
    widget.agent_tool_policy_combo.setCurrentIndex(widget.agent_tool_policy_combo.findData("read_only"))
    sync_handoff_access(widget, False)
    assert widget.agent_tool_policy_combo.currentData() == "read_only"
    widget.agent_tool_policy_combo.setCurrentIndex(widget.agent_tool_policy_combo.findData("full"))
    widget.agent_terminal_approval_checkbox.setChecked(True)
    assert not hasattr(widget, "chat_stop_btn")
    widget.chat_view.set_streaming_text("строка ответа\n\n" * 100)
    qtbot.waitUntil(lambda: "строка ответа" in widget.chat_view.toPlainText())
    _APP.processEvents()
    assert root.width() == 1100 and root.height() == 740
    assert widget.chat_input.isVisible()
    assert widget.chat_view.verticalScrollBar().maximum() > 0
    assert widget.chat_view.height() > widget.chat_composer_card.height()
    assert not widget.chat_send_btn.isEnabled()
    widget.chat_input.setPlainText("test")
    send_geometry = widget.chat_send_btn.geometry()
    widget.chat_send_btn.set_busy(True)
    widget.chat_input.clear()
    _APP.processEvents()
    assert widget.chat_send_btn.isEnabled()
    assert widget.chat_send_btn.geometry() == send_geometry
    assert widget.project_details_toggle.isChecked() is False
    assert widget.json_path_label.isVisible() is False
    widget.project_details_toggle.click()
    assert widget.json_path_label.isVisible()
    assert widget.save_file_btn.isVisible() and widget.run_btn.isVisible()
    assert widget.builder_settings_btn.isHidden()
    assert not widget.agent_terminal_approval_checkbox.isHidden()
    widget.agent_tool_policy_combo.setCurrentIndex(widget.agent_tool_policy_combo.findData("edit"))
    assert widget.agent_terminal_approval_checkbox.isHidden()
    widget.agent_tool_policy_combo.setCurrentIndex(widget.agent_tool_policy_combo.findData("full"))
    assert not widget.agent_terminal_approval_checkbox.isHidden()
    # Secondary panes can be hidden without losing the central editor.
    view_action = widget.workspace_view_menu.actions()[0]
    view_action.trigger()
    assert widget.project_panel.isHidden()
    view_action.trigger()
    assert widget.project_panel.isVisible()
    root.grab().save(".tmp-py/code-workspace-ux.png")


def test_workspace_menu_commands_share_button_state_and_execute_once(qtbot):
    from ide_interaction.codegen.gui.workspace_chrome import CommandAction
    button = QPushButton()
    qtbot.addWidget(button)
    calls = []
    button.clicked.connect(lambda: calls.append("save"))
    action = CommandAction(button, "Сохранить", button, "Ctrl+S")
    button.setEnabled(False)
    assert not action.isEnabled()
    action.trigger()
    assert not calls
    button.setEnabled(True)
    assert action.isEnabled()
    action.trigger()
    assert calls == ["save"]


def test_composer_settings_open_from_tools_without_changing_access(qtbot, display_font):
    from ide_interaction.codegen.gui.chat_panel import setup_chat_panel

    widget = _DummyCodegenWidget()
    qtbot.addWidget(widget)
    panel = setup_chat_panel(widget, widget)
    panel.resize(440, 600)
    widget.resize(440, 600)
    widget.show()
    panel.show()
    before = (widget.agent_tool_policy_combo.currentData(), widget.agent_terminal_approval_checkbox.isChecked())
    assert not widget.chat_settings_menu.isVisible()
    assert not widget.agent_terminal_approval_checkbox.isVisible()
    menu = widget.chat_attach_btn.menu()
    menu.popup(widget.chat_attach_btn.mapToGlobal(widget.chat_attach_btn.rect().topLeft()))
    menu.setActiveAction(widget.chat_settings_menu.menuAction())
    qtbot.keyClick(menu, Qt.Key.Key_Right)
    qtbot.waitUntil(widget.agent_terminal_approval_checkbox.isVisible)
    assert widget.codegen_chat_backend_combo.isVisible()
    assert (widget.agent_tool_policy_combo.currentData(), widget.agent_terminal_approval_checkbox.isChecked()) == before
    qtbot.mouseClick(widget.agent_terminal_approval_checkbox, Qt.MouseButton.LeftButton)
    assert not widget.agent_terminal_approval_checkbox.isChecked()
    assert widget.agent_tool_policy_combo.currentData() == before[0]
    qtbot.keyClick(widget.chat_settings_menu, Qt.Key.Key_Escape)
    menu.close()
    assert not widget.chat_settings_menu.isVisible()
    assert not widget.agent_terminal_approval_checkbox.isChecked()


def test_chat_history_popup_preserves_chat_width_and_filters_navigation(qtbot, display_font):
    from PySide6.QtCore import QPoint, QTimer
    from PySide6.QtWidgets import QSplitter
    from ide_interaction.codegen.gui.chat_panel import setup_chat_panel

    widget = _DummyCodegenWidget()
    qtbot.addWidget(widget)
    panel = setup_chat_panel(widget, widget)
    widget.resize(520, 680)
    panel.resize(widget.size())
    widget.show()
    panel.show()
    history, popup = widget.chat_history_panel, widget.chat_history_popup
    history.render([{"id": "first", "title": "Первый проект"},
                    {"id": "second", "title": "Второй проект"}], "first")
    assert panel.findChild(QSplitter, "codegenChatHistorySplitter") is None
    assert widget.chat_history_btn.accessibleName() == "История диалогов"
    assert widget.chat_history_btn.geometry().center().y() == widget.chat_search_btn.geometry().center().y()
    width = widget.chat_view.width()
    assert width == panel.contentsRect().width() - 16
    assert not popup.isVisible()
    # InstantPopup has a nested Qt event loop. Drive the actual button and
    # inspect/select from that loop rather than replacing showMenu with a stub.
    observed = []
    selected = []
    history.conversation_selected.connect(selected.append)

    def inspect_popup():
        observed.append(popup.isVisible())
        assert widget.chat_view.width() == width
        assert history.search.mapTo(popup, QPoint()).y() < history.entries.mapTo(popup, QPoint()).y()
        assert not history.toggle_button.isVisible()
        history.search.setText("Второй")
        assert history.entries.count() == 1
        item = history.entries.item(0)
        qtbot.mouseClick(history.entries.viewport(), Qt.MouseButton.LeftButton,
                         pos=history.entries.visualItemRect(item).center())

    QTimer.singleShot(20, inspect_popup)
    qtbot.mouseClick(widget.chat_history_btn, Qt.MouseButton.LeftButton)
    assert observed == [True] and selected == ["second"]
    assert not popup.isVisible() and widget.chat_view.width() == width
    history.set_busy(True)
    popup.popup(widget.chat_history_btn.mapToGlobal(widget.chat_history_btn.rect().bottomLeft()))
    qtbot.waitUntil(popup.isVisible)
    assert not history.entries.isEnabled() and not history.new_button.isEnabled()
    qtbot.keyClick(history.search, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: not popup.isVisible())


def test_chat_drop_keeps_text_as_text_and_files_as_attachments(qtbot, tmp_path):
    from PySide6.QtCore import QMimeData, QPoint, QPointF, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDropEvent
    from ui_common.agent_chat.composer import ChatComposer
    editor = ChatComposer()
    editor.set_file_drop_enabled(True)
    qtbot.addWidget(editor)
    editor.show()
    dropped = []
    editor.files_dropped.connect(dropped.append)
    mime = QMimeData()
    mime.setText("Explain this function")
    enter = QDragEnterEvent(QPoint(8, 8), Qt.DropAction.CopyAction, mime,
                           Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    editor.dragEnterEvent(enter)
    event = QDropEvent(QPointF(8, 8), Qt.DropAction.CopyAction, mime,
                       Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    editor.dropEvent(event)
    assert editor.toPlainText() == "Explain this function"
    assert dropped == []
    path = tmp_path / "example.py"
    path.write_text("pass", encoding="utf-8")
    files = QMimeData()
    files.setUrls([QUrl.fromLocalFile(str(path))])
    event = QDropEvent(QPointF(8, 8), Qt.DropAction.CopyAction, files,
                       Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    editor.dropEvent(event)
    assert [[Path(item) for item in row] for row in dropped] == [[path]]


def test_codegen_path_label_tooltip_escapes_markup():
    host = SimpleNamespace(tr=lambda text: text)
    label = QLabel()
    path = Path("C:/tmp/project <draft&1>/scenario.json")

    CodegenWidget._set_elided_path_label(host, label, path, empty_text="empty")

    tooltip = label.toolTip()
    assert label.textFormat() == Qt.TextFormat.PlainText
    assert tooltip.startswith("<qt>")
    assert "project &lt;draft&amp;1&gt;" in tooltip
    assert "<draft&1>" not in tooltip


def test_codegen_llm_status_tooltip_escapes_dynamic_values():
    host = SimpleNamespace(
        tr=lambda text: text,
        check_llm_btn=QPushButton(),
        llm_status_label=QLabel(),
    )

    CodegenWidget._on_llm_status_finished(
        host,
        {
            "available": True,
            "profile_label": "<open&ai>",
            "provider": "<open&ai>",
            "model_label": "gpt<5>",
            "model": "gpt<5>",
        },
    )

    tooltip = host.llm_status_label.toolTip()
    assert tooltip.startswith("<qt>")
    assert "Источник: &lt;open&amp;ai&gt;" in tooltip
    assert "Модель: gpt&lt;5&gt;" in tooltip


def test_codegen_current_file_display_syncs_header_and_code_tab():
    host = SimpleNamespace(
        tr=lambda text: text,
        current_file_label=QLabel(),
        code_tab_file_label=QLabel(),
    )

    CodegenWidget._set_current_file_display(
        host,
        "C:/tmp/project <draft&1>/main.py",
        color="#4ec9b0",
    )

    assert host.current_file_label.text() == "main.py"
    assert host.code_tab_file_label.text() == "C:/tmp/project <draft&1>/main.py"
    assert "#4ec9b0" in host.current_file_label.styleSheet()
    assert "#4ec9b0" in host.code_tab_file_label.styleSheet()
    assert "&lt;draft&amp;1&gt;" in host.current_file_label.toolTip()


def test_codegen_chat_attachment_chip_escapes_path_tooltip(tmp_path):
    widget = _DummyCodegenActionsWidget()
    attachment = tmp_path / "attach & draft.py"
    attachment.write_text("draft", encoding="utf-8")

    widget.chat_attachment_controller.add_paths([attachment])

    chip = widget.chat_attachments_layout.itemAt(0).widget()
    label = chip.findChild(QLabel)
    assert label is not None
    tooltip = label.toolTip()
    assert label.textFormat() == Qt.TextFormat.PlainText
    assert tooltip.startswith("<qt>")
    assert "attach &amp; draft.py" in tooltip
    assert "attach & draft.py" not in tooltip

    widget.deleteLater()
    _APP.processEvents()


def test_codegen_chat_context_file_actions_resolve_existing_files(tmp_path):
    current_file = tmp_path / "current.py"
    selected_file = tmp_path / "selected.py"
    current_file.write_text("print('current')", encoding="utf-8")
    selected_file.write_text("print('selected')", encoding="utf-8")
    dropped: list[str] = []
    explorer = SimpleNamespace(selected_path=lambda: selected_file)
    host = SimpleNamespace(
        _current_code_file=str(current_file),
        _get_active_editor_file_path=lambda: current_file,
        chat_attachment_controller=SimpleNamespace(
            add_paths=lambda paths: dropped.extend(str(path) for path in paths)
        ),
        file_explorer=explorer,
    )

    assert CodegenWidget._chat_context_current_file(host) == current_file
    assert CodegenWidget._chat_context_selected_project_file(host) == selected_file

    CodegenWidget._attach_chat_context_file(host, current_file)
    CodegenWidget._attach_chat_context_file(host, selected_file)

    assert dropped == [str(current_file), str(selected_file)]


def test_codegen_chat_context_file_actions_ignore_missing_files(tmp_path):
    missing_file = tmp_path / "missing.py"
    host = SimpleNamespace(
        _current_code_file=str(missing_file),
        _get_active_editor_file_path=lambda: missing_file,
        file_explorer=SimpleNamespace(selected_path=lambda: tmp_path),
    )

    assert CodegenWidget._chat_context_current_file(host) is None
    assert CodegenWidget._chat_context_selected_project_file(host) is None


def test_codegen_chat_context_references_insert_prompt_text(tmp_path):
    current_file = tmp_path / "current.py"
    current_file.write_text("print('current')", encoding="utf-8")
    selection = SimpleNamespace(
        file_path=str(current_file),
        selected_text="print('current')",
        start=0,
        end=16,
    )
    snapshot = SimpleNamespace(file_path=str(current_file), selection=selection)
    host = SimpleNamespace(
        chat_input=QTextEdit(),
        _current_code_file=str(current_file),
        _get_active_editor_file_path=lambda: current_file,
        _get_active_editor_snapshot=lambda: snapshot,
    )
    host._chat_context_current_file = lambda: CodegenWidget._chat_context_current_file(host)
    host._insert_chat_prompt_text = lambda text: CodegenWidget._insert_chat_prompt_text(
        host,
        text,
    )
    host._chat_context_current_file_reference = (
        lambda: CodegenWidget._chat_context_current_file_reference(host)
    )
    host._chat_context_selection_reference = (
        lambda: CodegenWidget._chat_context_selection_reference(host)
    )

    assert CodegenWidget._chat_context_current_file_reference(host) == f"@file:{current_file}"
    assert (
        CodegenWidget._chat_context_selection_reference(host)
        == f"@selection:{current_file}:0-16"
    )

    CodegenWidget._insert_current_file_reference_to_chat(host)
    CodegenWidget._insert_selection_reference_to_chat(host)

    assert host.chat_input.toPlainText().splitlines() == [
        f"@file:{current_file}",
        f"@selection:{current_file}:0-16",
    ]


def test_codegen_chat_context_selection_reference_requires_selected_text(tmp_path):
    current_file = tmp_path / "current.py"
    current_file.write_text("print('current')", encoding="utf-8")
    snapshot = SimpleNamespace(
        file_path=str(current_file),
        selection=SimpleNamespace(
            file_path=str(current_file),
            selected_text="",
            start=0,
            end=0,
        ),
    )
    host = SimpleNamespace(
        _current_code_file=str(current_file),
        _get_active_editor_file_path=lambda: current_file,
        _get_active_editor_snapshot=lambda: snapshot,
    )
    host._chat_context_current_file = lambda: CodegenWidget._chat_context_current_file(host)

    assert CodegenWidget._chat_context_selection_reference(host) == ""
