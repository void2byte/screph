from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QCoreApplication, QTimer, Qt
from PySide6.QtWidgets import QApplication, QDialog

from ide_interaction import project_handoff_choice as choice
from ide_interaction.agent_handoff_v2.project_file_policy import PROJECT_FILE_CATEGORIES, normalize_project_file_policy
from settings_modules.settings_manager import SettingsManager


def test_policy_is_one_typed_setting_with_validated_categories():
    from ide_interaction.settings_schema import iter_ide_interaction_specs
    from settings_core import SettingsValidationError
    specs = {spec.key: spec for spec in iter_ide_interaction_specs()}
    assert "agent_handoff.project_file_policy.copy_categories" not in specs
    policy = specs["agent_handoff.project_file_policy"]
    assert policy.validate({"copy_categories": ["images"]}) == {"copy_categories": ["images"]}
    with pytest.raises(SettingsValidationError):
        policy.validate({"copy_categories": ["unknown"]})


def _click_dialog(qtbot, categories=(), *, cancel=False, remember=False):
    def act():
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, choice.ProjectHandoffChoiceDialog)
        assert dialog.details.isHidden()
        dialog.remember_checkbox.setChecked(remember)
        dialog.policy_editor.set_policy({"copy_categories": list(categories)})
        qtbot.mouseClick(dialog.cancel_button if cancel else dialog.continue_button, Qt.MouseButton.LeftButton)
    QTimer.singleShot(0, act)


@pytest.mark.parametrize("categories", [[], list(PROJECT_FILE_CATEGORIES), ["images"], ["project_document", "runtime"]])
def test_remember_choice_survives_store_reload(qtbot, tmp_path, monkeypatch, categories):
    policy = normalize_project_file_policy({"copy_categories": categories})
    path = str(tmp_path / "settings.json")
    settings = SettingsManager(settings_file=path)
    assert settings.get_setting("agent_handoff.project_file_policy") == {"copy_categories": []}
    assert settings.get_setting("agent_handoff.ask_project_file_policy") is True
    _click_dialog(qtbot, categories, remember=True)
    assert choice.choose_project_file_policy(settings) == policy
    reloaded = SettingsManager(settings_file=path)
    assert reloaded.get_setting("agent_handoff.project_file_policy") == policy
    assert reloaded.get_setting("agent_handoff.ask_project_file_policy") is False
    monkeypatch.setattr(choice.ProjectHandoffChoiceDialog, "exec", lambda _: pytest.fail("remembered choice displayed dialog"))
    assert choice.choose_project_file_policy(reloaded) == policy


def test_one_time_choice_repeats_dialog_and_cancel_changes_nothing(qtbot, tmp_path):
    settings = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    _click_dialog(qtbot, ["images"])
    assert choice.choose_project_file_policy(settings) == {"copy_categories": ["images"]}
    assert settings.get_setting("agent_handoff.project_file_policy") == {"copy_categories": []}
    assert settings.get_setting("agent_handoff.ask_project_file_policy") is True
    _click_dialog(qtbot, cancel=True, remember=True)
    assert choice.choose_project_file_policy(settings) is None
    assert settings.get_setting("agent_handoff.project_file_policy") == {"copy_categories": []}
    assert settings.get_setting("agent_handoff.ask_project_file_policy") is True


def test_spoiler_is_compact_expandable_and_retranslated(qtbot, monkeypatch):
    dialog = choice.ProjectHandoffChoiceDialog({"copy_categories": []})
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.details.isHidden()
    assert dialog.continue_button.isDefault()
    qtbot.mouseClick(dialog.details_toggle, Qt.MouseButton.LeftButton)
    assert dialog.details.isVisible()
    QCoreApplication.processEvents()
    assert dialog.details.height() >= dialog.details.heightForWidth(dialog.details.width())
    assert "кадры" in dialog.details.text()
    assert "конфликтовать" in dialog.details.text()
    assert "автоматически" in dialog.details.text()
    monkeypatch.setattr(dialog, "tr", lambda text: "translated: " + text)
    QCoreApplication.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
    assert dialog.details_toggle.text().startswith("translated: ")
    assert dialog.remember_checkbox.text().startswith("translated: ")
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    assert dialog.result() == QDialog.DialogCode.Rejected


def test_cancelled_dispatch_never_calls_backend(qtbot, tmp_path, monkeypatch):
    from screen_selector.selector.application import code_tool_service as service
    from tests.test_code_tool_handoff_status import _handler
    handler = _handler(qtbot)
    handler.main_window_ref.settings_manager = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    calls = []
    backend = SimpleNamespace(mode="generic_manual", display_name="Manual", send_generation_request=lambda **kw: calls.append(kw))
    monkeypatch.setattr(service, "_resolve_backend", lambda _, *, selection=None: backend)
    _click_dialog(qtbot, cancel=True)
    result = service.send_code_context(handler, str(tmp_path), str(tmp_path / "project.json"), explicit_request=True)
    assert result.status == "cancelled"
    assert result.code == "project_handoff_cancelled"
    assert not calls
    assert not (tmp_path / "screph_agent_handoff").exists()


def test_dispatch_freezes_choice_before_deferred_sender(qtbot, tmp_path, monkeypatch):
    from screen_selector.selector.application import code_tool_service as service
    from tests.test_code_tool_handoff_status import _handler
    handler = _handler(qtbot)
    settings = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    handler.main_window_ref.settings_manager = settings
    pending, received = [], []
    backend = SimpleNamespace(mode="codex_cli", display_name="Codex", send_generation_request=lambda **kw: received.append(kw["project_file_policy"]))
    monkeypatch.setattr(service, "_resolve_backend", lambda _, *, selection=None: backend)
    monkeypatch.setattr(service, "_schedule_native_codex_generation", lambda _, sender, *a, **kw: pending.append(sender))
    _click_dialog(qtbot, ["images"])
    service.send_code_context(handler, str(tmp_path), str(tmp_path / "project.json"), explicit_request=True)
    settings.set_setting("agent_handoff.project_file_policy", {"copy_categories": []})
    pending[0]()
    assert received == [{"copy_categories": ["images"]}]


def test_settings_tab_edits_preferences_and_preserves_remembered_choice(qtbot, tmp_path, monkeypatch):
    from gui.ide_interaction_tab import IdeInteractionTab
    from i18n import translation_manager
    monkeypatch.setattr(translation_manager, "_translation_manager", None)
    from tests.test_ide_tab_retranslation import _ConnectionCard
    monkeypatch.setattr("llm.ui.codex_connection.CodexConnectionCard", _ConnectionCard)
    path = str(tmp_path / "settings.json")
    settings = SettingsManager(settings_file=path)
    tab = IdeInteractionTab(settings_manager=settings)
    qtbot.addWidget(tab)
    tab.project_file_policy_editor.mode_combo.setCurrentIndex(2)
    assert not tab.project_file_policy_editor.categories_widget.isHidden()
    tab.project_file_policy_editor.checkboxes["images"].setChecked(True)
    tab.ask_project_file_policy_checkbox.setChecked(False)
    reloaded = SettingsManager(settings_file=path)
    assert reloaded.get_setting("agent_handoff.project_file_policy") == {"copy_categories": ["images"]}
    assert reloaded.get_setting("agent_handoff.ask_project_file_policy") is False
    tab.ask_project_file_policy_checkbox.setChecked(True)
    _click_dialog(qtbot, ["runtime"], remember=True)
    remembered = {"copy_categories": ["runtime"]}
    assert choice.choose_project_file_policy(settings) == remembered
    tab.send_to_ide_checkbox.toggle()
    exported = tab.get_config()["IDE_INTERACTION"]
    assert exported["project_file_policy"] == remembered
    assert exported["ask_project_file_policy"] is False
    assert settings.get_setting("agent_handoff.project_file_policy") == remembered
    assert settings.get_setting("agent_handoff.ask_project_file_policy") is False
    tab.show()
    assert tab.project_file_policy_editor.policy() == remembered
    assert not tab.ask_project_file_policy_checkbox.isChecked()
    tab.translation_manager.cleanup()


def test_settings_tab_does_not_save_unreadable_or_stale_neighbors(qtbot, tmp_path, monkeypatch):
    from gui.ide_interaction_tab import IdeInteractionTab
    from i18n import translation_manager
    from tests.test_ide_tab_retranslation import _ConnectionCard

    monkeypatch.setattr(translation_manager, "_translation_manager", None)
    monkeypatch.setattr("llm.ui.codex_connection.CodexConnectionCard", _ConnectionCard)
    path = str(tmp_path / "settings.json")
    settings = SettingsManager(settings_file=path)
    settings.set_setting("pearai.extra_args", "--trace")
    read = settings.get_setting
    write = settings.set_setting
    writes = []

    def fail_one_read(key, *args, **kwargs):
        if key == "pearai.extra_args" and kwargs.get("expected_type") is str:
            raise TypeError("cannot read launch arguments")
        return read(key, *args, **kwargs)

    def record_write(key, value, *args, **kwargs):
        writes.append((key, value))
        return write(key, value, *args, **kwargs)

    monkeypatch.setattr(settings, "get_setting", fail_one_read)
    monkeypatch.setattr(settings, "set_setting", record_write)
    tab = IdeInteractionTab(settings_manager=settings)
    qtbot.addWidget(tab)
    try:
        tab.show()
        tab.load_config({})
        assert tab.pearai_args_edit.text() == ""
        assert not writes
        write("codex_vscode.extra_args", "--reuse-window")
        tab.code_mode_combo.setCurrentIndex(tab.code_mode_combo.findData("codex_vscode"))
        tab.send_to_ide_checkbox.toggle()
        exported = tab.get_config()["IDE_INTERACTION"]
        assert exported["code_mode"] == "codex_vscode"
        assert writes == [("code.mode", "codex_vscode"), ("ide.send_to_ide_enabled", True)]
        reloaded = SettingsManager(settings_file=path)
        assert reloaded.get_setting("pearai.extra_args") == "--trace"
        assert reloaded.get_setting("codex_vscode.extra_args") == "--reuse-window"
    finally:
        tab.translation_manager.cleanup()


def test_direct_code_project_handoff_cancels_before_request_builder(qtbot, tmp_path, monkeypatch):
    from tests.test_codegen_chat_request_builder import _DummyRequestWidget
    from ide_interaction.codegen.gui import agent_chat_controller as controller
    widget = _DummyRequestWidget(tmp_path)
    qtbot.addWidget(widget)
    monkeypatch.setattr(controller, "choose_project_file_policy", lambda *_: None)
    monkeypatch.setattr(widget._agent_request_builder, "build", lambda _: pytest.fail("cancel prepared a handoff"))
    with pytest.raises(choice.ProjectHandoffCancelled):
        widget._build_chat_request(user_message="edit project")
    assert not (tmp_path / "screph_agent_handoff").exists()


@pytest.mark.parametrize("external_payload", [False, True])
def test_direct_code_choice_is_captured_only_for_new_handoff(qtbot, tmp_path, monkeypatch, external_payload):
    from tests.test_codegen_chat_request_builder import _DummyRequestWidget
    from ide_interaction.codegen.gui import agent_chat_controller as controller
    widget = _DummyRequestWidget(tmp_path)
    qtbot.addWidget(widget)
    choices, inputs = [], []
    monkeypatch.setattr(controller, "choose_project_file_policy", lambda *_: choices.append("partial") or {"copy_categories": ["images"]})
    if external_payload:
        widget.external_handoff_controller.state.payload = {"already": "prepared"}

    class Captured(Exception):
        pass

    def capture(build_input):
        inputs.append(build_input)
        raise Captured()

    monkeypatch.setattr(widget._agent_request_builder, "build", capture)
    with pytest.raises(Captured):
        widget._build_chat_request(user_message="edit project")
    assert choices == ([] if external_payload else ["partial"])
    assert inputs[0].project_file_policy == (None if external_payload else {"copy_categories": ["images"]})


def test_selection_choice_cancellation_precedes_snapshot_worker(qtbot, tmp_path, monkeypatch):
    from tests.test_ide_selection_handoff_status import _window, _V2Sender
    from screen_selector.selector.application import selection_ide_handoff_service as selection
    window, element, _ = _window(qtbot, tmp_path)
    sender = _V2Sender([(True, "")])
    service = selection.SelectionIdeHandoffService(window, sender_factories={"codex_vscode": lambda: sender})
    monkeypatch.setattr(choice, "choose_project_file_policy", lambda *_: None)
    monkeypatch.setattr(selection, "prepare_selection_snapshot", lambda *_: pytest.fail("cancel started snapshot worker"))
    service.handle_element_created(element.id)
    service.handle_annotation_updated(element.id, element.description_human)
    assert not sender.calls
    assert service.pending_unmaterialized_count == 0


@pytest.mark.parametrize("policy", [None, {"copy_categories": ["images"]}])
def test_agent_context_choice_precedes_launch_and_forwards_policy(tmp_path, monkeypatch, policy):
    from ai_agent.action_registry import build_default_action_registry
    from ai_agent.adapters.codegen import CodegenAgentAdapter
    from ai_agent.contracts import ActionRequest, ActionStatus
    project = tmp_path / "project.json"
    project.write_text('{"json_role":"canonical_project"}', encoding="utf-8")
    calls = []
    backend = SimpleNamespace(open=lambda workspace: calls.append("open") or True,
        send_context=lambda *args, **kwargs: calls.append(kwargs) or tmp_path / "request.json")
    adapter = CodegenAgentAdapter()
    monkeypatch.setattr(adapter, "_resolve_backend", lambda _: (backend, None))
    monkeypatch.setattr(choice, "choose_project_file_policy", lambda *_: policy)
    spec = build_default_action_registry().get("codegen.send_context")
    request = ActionRequest(kind=spec.kind, input_payload={"context": {
        "project_json_path": str(project), "workspace": str(tmp_path)}})
    result = adapter._apply_action(request, spec)
    if policy is None:
        assert result.status is ActionStatus.BLOCKED
        assert result.error_code == "agent.codegen.handoff_cancelled"
        assert not calls
    else:
        assert result.status is ActionStatus.APPLIED
        assert calls == ["open", {"project_file_policy": policy}]


def test_agent_tree_module_cancel_does_not_create_task_or_open_code(tmp_path, monkeypatch):
    from ai_agent.action_registry import build_default_action_registry
    from ai_agent.adapters.tree_modules import TreeModulesAgentAdapter
    from ai_agent.contracts import ActionRequest, ActionStatus
    from tests.test_ai_agent_tree_codegen_live import _make_tree_module_canvas
    canvas, *_ = _make_tree_module_canvas(tmp_path)
    adapter = TreeModulesAgentAdapter(canvas_controller=canvas)
    monkeypatch.setattr(choice, "choose_project_file_policy", lambda *_: None)
    monkeypatch.setattr(adapter, "_service_or_error", lambda _: (
        SimpleNamespace(create_agent_task=lambda *_: pytest.fail("cancel created task")), None))
    monkeypatch.setattr(adapter, "_resolve_codegen_backend", lambda _: pytest.fail("cancel resolved code host"))
    spec = build_default_action_registry().get("tree_module.send_to_screph_code")
    result = adapter._apply_action(ActionRequest(kind=spec.kind, input_payload={"module_id": "module_login_form"}), spec)
    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.tree_module.handoff_cancelled"
