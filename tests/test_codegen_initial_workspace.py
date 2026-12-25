from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QWidget


@pytest.fixture
def workspace_windows(monkeypatch, qtbot, tmp_path):
    from ide_interaction.codegen.agent_core.conversation_replay import CodegenConversationIdentity
    from ide_interaction.codegen.editor_host import monaco_host
    from ide_interaction.codegen.editor_host.external_lsp import ExternalLspProvider
    from ide_interaction.codegen.gui import codegen_widget, codegen_window
    from ide_interaction.codegen.gui.code_navigation_controller import CodeNavigationController
    from ide_interaction.codegen.gui.external_handoff_controller import CodegenExternalHandoffController
    from ide_interaction.codegen.gui.explorer import FileExplorerWidget
    from ide_interaction.codegen.gui import conversation_replay_controller
    from ide_interaction.codegen.feedback import integration

    default_workspace = tmp_path / "config" / "automation_runtime" / "project"
    monkeypatch.setattr(codegen_widget, "DEFAULT_PROJECTS_DIR", str(default_workspace))
    monkeypatch.setattr(
        codegen_widget, "get_runtime_file", lambda *parts: tmp_path / "config" / Path(*parts),
    )
    settings = SimpleNamespace(
        get_setting=lambda key, default=None, **kwargs: default,
        set_setting=lambda key, value: True,
    )
    explorer_roots, lsp_roots, handoff_calls, windows = [], [], [], []
    original_set_root = FileExplorerWidget.set_root_path

    def set_explorer_root(explorer, root):
        explorer_roots.append(Path(root))
        return original_set_root(explorer, root)

    monkeypatch.setattr(FileExplorerWidget, "set_root_path", set_explorer_root)

    class Editor:
        def __init__(self, parent=None):
            self._widget = QWidget(parent)

        def widget(self):
            return self._widget

        def dispatch_command(self, command):
            pass

        def close(self):
            self._widget.deleteLater()

    class LspController:
        def __init__(self, *, workspace_root, **kwargs):
            lsp_roots.append(Path(workspace_root))

        def set_workspace_root(self, root):
            lsp_roots.append(Path(root))

        def handle_bridge_event(self, event):
            pass

        def diagnostics(self):
            return ()

        def close(self, *, done=None):
            if done is not None:
                done()

    monkeypatch.setattr(
        "ide_interaction.codegen.gui.ui_generation_tab._create_primary_monaco_editor", Editor,
    )
    monkeypatch.setattr(monaco_host.MonacoEditorHost, "is_available", classmethod(lambda cls: True))
    monkeypatch.setattr(monaco_host.MonacoEditorHost, "is_ready", classmethod(lambda cls: True))
    monkeypatch.setattr(monaco_host, "MonacoExternalLspController", LspController)
    monkeypatch.setattr(monaco_host, "build_python_lsp_provider", lambda: ExternalLspProvider(
        "test_python", "Test Python", ("python",), ("completion",), ("test-lsp",),
    ))
    # Keep real window/widget/editor composition while excluding unrelated
    # discovery, persistent state, indexing jobs, and feedback services.
    for method in ("_restore_ui_state", "_connect_ui_persistence", "_check_llm_status",
                   "_refresh_codegen_chat_model_picker", "_refresh_codegen_conversation_identity"):
        monkeypatch.setattr(codegen_widget.CodegenWidget, method, lambda *args, **kwargs: None)
    monkeypatch.setattr(CodeNavigationController, "configure", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        conversation_replay_controller, "current_codegen_conversation_identity",
        lambda: CodegenConversationIdentity(
            session_id="test-session", conversation_id="test-conversation",
            persistence_dir=tmp_path / "conversations", backend="codex",
        ),
    )
    monkeypatch.setattr(
        CodegenExternalHandoffController, "start_polling", lambda self: handoff_calls.append("poll"),
    )
    monkeypatch.setattr(
        CodegenExternalHandoffController, "apply", lambda self: handoff_calls.append("apply"),
    )
    monkeypatch.setattr(codegen_window.CodegenWindow, "_init_theme_menu", lambda self: None)
    monkeypatch.setattr(codegen_window.CodegenWindow, "_maybe_schedule_flow_smoke", lambda self: None)
    monkeypatch.setattr(integration, "install_codegen_feedback", lambda window: None)

    def create(*, qtbot_track=True, **kwargs):
        window = codegen_window.CodegenWindow(settings_manager=settings, **kwargs)
        if qtbot_track:
            qtbot.addWidget(window)
        windows.append(window)
        return window

    yield SimpleNamespace(
        create=create,
        default=default_workspace,
        explorer_roots=explorer_roots,
        lsp_roots=lsp_roots,
        handoff_calls=handoff_calls,
    )

    for window in windows:
        from shiboken6 import isValid
        if not isValid(window):
            continue
        window.codegen_widget.stop_background_tasks()
        window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_first_launch_creates_default_before_explorer_and_lsp(workspace_windows):
    window = workspace_windows.create()

    assert workspace_windows.default.is_dir()
    assert window.codegen_widget._output_dir is None
    assert window.codegen_widget._project_json is None
    assert workspace_windows.explorer_roots[0] == workspace_windows.default.resolve()
    assert workspace_windows.lsp_roots[0] == workspace_windows.default.resolve()
    assert workspace_windows.handoff_calls == ["poll", "apply"]


@pytest.mark.parametrize("width", [1100, 1440])
def test_first_window_uses_explicit_workspace_panel_defaults(
    workspace_windows, monkeypatch, width, record_property,
):
    import os
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QFont, QFontDatabase
    from ide_interaction.codegen.gui.codegen_widget import CodegenWidget
    application = QApplication.instance()
    previous_font = application.font()
    if os.name == "nt" and application.platformName() == "offscreen":
        if "Segoe UI" not in QFontDatabase.families():
            QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / "segoeui.ttf"))
        application.setFont(QFont("Segoe UI", 9))
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(workspace_windows.default.parents[1]))
    # This regression needs the real layout restoration excluded by the fixture.
    monkeypatch.setattr(CodegenWidget, "_restore_ui_state",
                        lambda widget: widget._shell_controller.restore_ui_state(widget))
    try:
        window = workspace_windows.create()
        window.resize(width, 900)
        window.show()
        application.processEvents()
        widget = window.codegen_widget
        splitter = widget._main_splitter
        sizes = splitter.sizes()
        record_property("first_show_panels", sizes)
        record_property("composer_height", widget.chat_composer_card.height())
        assert 160 <= sizes[0] <= 250, sizes
        assert sizes[1] >= (600 if width == 1440 else 400), sizes
        assert sizes[2] >= (500 if width == 1440 else 350), sizes
        assert 90 <= widget.chat_composer_card.height() <= 180

        widget.file_explorer._title.setToolTip("long workspace " * 100)
        widget.chat_view.setPlainText("a long unbroken response " * 200)
        widget.code_tab_file_label.setText("long_file_name_" * 30)
        application.processEvents()
        assert splitter.sizes() == sizes

        splitter.setSizes([300, 500, 400])
        manual_sizes = splitter.sizes()
        widget._shell_controller.save_splitter_state(widget)
        window.hide()
        window.show()
        application.processEvents()
        assert splitter.sizes() == manual_sizes

        reopened = workspace_windows.create()
        reopened.resize(width, 900)
        reopened.show()
        application.processEvents()
        assert reopened.codegen_widget._main_splitter.sizes() == manual_sizes
    finally:
        application.setFont(previous_font)


def test_first_launch_preserves_default_creation_failure(workspace_windows):
    workspace_windows.default.parent.mkdir(parents=True)
    workspace_windows.default.write_text("blocked", encoding="utf-8")

    with pytest.raises(FileExistsError):
        workspace_windows.create()

    assert workspace_windows.default.read_text(encoding="utf-8") == "blocked"
    assert not workspace_windows.explorer_roots
    assert not workspace_windows.lsp_roots


def test_existing_workspace_only_does_not_create_unused_default(workspace_windows, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    window = workspace_windows.create(output_dir=workspace, workspace_only=True)

    assert window.codegen_widget._output_dir == workspace.resolve()
    assert window.codegen_widget._project_json is None
    assert workspace_windows.explorer_roots[0] == workspace.resolve()
    assert workspace_windows.lsp_roots[0] == workspace.resolve()
    assert not workspace_windows.default.exists()
    assert not workspace_windows.handoff_calls


@pytest.mark.parametrize(
    "project_descriptor, explicit_output", [(True, False), (False, True), (True, True)],
)
def test_declared_workspace_binds_before_unavailable_default(
    workspace_windows, tmp_path, project_descriptor, explicit_output,
):
    workspace_windows.default.parent.mkdir(parents=True)
    workspace_windows.default.write_text("blocked", encoding="utf-8")
    project = tmp_path / "project"
    project.mkdir()
    descriptor = project / "project.json"
    descriptor.write_text("{}", encoding="utf-8")
    output = tmp_path / "code"
    output.mkdir()
    selected = output if explicit_output else project
    window = workspace_windows.create(
        project_json=descriptor if project_descriptor else None,
        output_dir=output if explicit_output else None,
    )

    assert workspace_windows.explorer_roots[0] == selected.resolve()
    assert workspace_windows.lsp_roots[0] == selected.resolve()
    assert all(root == selected.resolve() for root in workspace_windows.explorer_roots)
    assert all(root == selected.resolve() for root in workspace_windows.lsp_roots)
    assert window.codegen_widget._output_dir == selected
    assert window.codegen_widget._project_json == (descriptor if project_descriptor else None)
    assert workspace_windows.default.read_text(encoding="utf-8") == "blocked"
    assert workspace_windows.handoff_calls == ["poll", "apply"]


@pytest.mark.parametrize("invalid_kind", ["missing", "file"])
def test_invalid_declared_workspace_is_never_created_or_substituted(
    workspace_windows, tmp_path, invalid_kind,
):
    root = tmp_path / "invalid"
    if invalid_kind == "file":
        root.write_text("keep", encoding="utf-8")
    expected_error = FileNotFoundError if invalid_kind == "missing" else ValueError

    with pytest.raises(expected_error):
        workspace_windows.create(output_dir=root)

    assert not workspace_windows.default.exists()
    assert not workspace_windows.explorer_roots
    assert not workspace_windows.lsp_roots
    if invalid_kind == "file":
        assert root.read_text(encoding="utf-8") == "keep"
    else:
        assert not root.exists()
