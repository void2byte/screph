"""Desktop handoff never becomes a native turn or an implicit provider switch."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from runtime.agent_hosts.codex import desktop
from runtime.agent_hosts.codex.settings import USE_DESKTOP_KEY, use_desktop_ui
from runtime.dependencies.codex import CodexRuntimeError
from ide_interaction.codex_cli import CodexCLIInteraction
from tests.test_codex_windows import Settings
from tests.test_agent_handoff_v2 import _write_project


@pytest.fixture
def harness(tmp_path, monkeypatch):
    from ide_interaction import codex_desktop
    from ide_interaction.codegen import agent_runtime
    from ide_interaction.agent_handoff_v2.control_store import ControlStore
    from runtime.dependencies import codex
    from llm.core import execution_policy

    settings, opened = Settings(), []
    store = ControlStore(tmp_path / "desktop.sqlite3")
    prepare = codex_desktop.prepare_agent_handoff
    monkeypatch.setattr(codex_desktop, "prepare_agent_handoff", lambda **kw: prepare(**kw, control_store=store))
    monkeypatch.setattr(agent_runtime, "list_codegen_instances", lambda **_: [])
    monkeypatch.setattr(execution_policy, "execution_policy_for_dispatch", lambda: None)
    monkeypatch.setattr(desktop.os, "startfile", lambda *args: opened.append(args))
    def unexpected_cli(*_):
        raise AssertionError("Desktop must not launch or discover a CLI/account runtime")
    monkeypatch.setattr(codex, "selected_executable", unexpected_cli)
    project = _write_project(tmp_path)
    return SimpleNamespace(settings=settings, opened=opened, store=store,
                           project=project, adapter=CodexCLIInteraction(settings))


def test_desktop_default_is_typed_and_rejects_invalid_values():
    from settings_core import SettingsValidationError
    from settings_modules.settings_registry import build_settings_registry
    spec = build_settings_registry().get(USE_DESKTOP_KEY)
    assert spec.default is True and spec.owner == "codex_agent"
    assert spec.validate(False) is False
    with pytest.raises(SettingsValidationError):
        spec.validate("unknown-interface")
    assert use_desktop_ui(Settings())


@pytest.mark.parametrize("expected, actual", [("desktop", False), ("custom", True)])
def test_queued_presentation_change_fails_before_any_launch(tmp_path, harness, expected, actual):
    harness.settings.set_setting(USE_DESKTOP_KEY, actual)
    with pytest.raises(CodexRuntimeError) as error:
        harness.adapter.send_generation_request(
            tmp_path, harness.project, None, expected_presentation=expected)
    assert error.value.code == "coding_presentation_changed"
    assert not harness.opened and harness.adapter.last_session is None


def test_desktop_url_encodes_path_and_prompt_without_shell_interpolation(tmp_path):
    workspace = tmp_path / "Тест & space"
    workspace.mkdir()
    prompt = 'literal & $(expression) # "quotes" + % newline\n中文'
    url = desktop.new_task_url(workspace, prompt=prompt)
    parts = urlsplit(url)
    assert parts.scheme == "codex" and parts.netloc == "threads" and parts.path == "/new"
    assert parse_qs(parts.query) == {"path": [str(workspace.resolve())], "prompt": [prompt]}
    assert not parts.fragment
    with pytest.raises(CodexRuntimeError, match="too long"):
        desktop.new_task_url(workspace, prompt="界" * 9000)


def test_default_task_opens_desktop_with_immutable_context_and_truthful_receipt(tmp_path, harness):
    h = harness
    path = h.adapter.send_generation_request(tmp_path, h.project, None)
    assert h.adapter.last_presentation == "desktop" and h.adapter.last_session is None
    assert path.suffix == ".md" and path.is_file()
    assert len(h.opened) == 1 and h.opened[0][1] == "open"
    query = parse_qs(urlsplit(h.opened[0][0]).query)
    assert path.relative_to(tmp_path).as_posix() in query["prompt"][0]
    assert "Project data (JSON)" in path.read_text(encoding="utf-8")
    assert "Project data (JSON)" not in query["prompt"][0]
    snapshot = h.store.delivery_snapshot(path.stem)
    assert snapshot["delivery"]["adapter_profile_id"] == "codex_desktop"
    assert snapshot["delivery"]["state"] == "adapter_accepted"
    kinds = {e["kind"] for e in snapshot["evidence"]}
    assert kinds == {"bundle_materialized", "transport_accepted"}
    summary = json.loads(next(e["summary_json"] for e in snapshot["evidence"] if e["kind"] == "bundle_materialized"))
    assert summary["prompt_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    from ide_interaction.agent_handoff_v2.errors import DuplicateSubmissionRiskError
    with pytest.raises(DuplicateSubmissionRiskError):
        h.store.claim_delivery(path.stem, lease_owner="retry-same-delivery")
    assert len(h.opened) == 1


@pytest.mark.parametrize("failure", ["missing_app", "cancelled"])
def test_failed_or_cancelled_handoff_does_not_start_a_cli_turn(tmp_path, harness, monkeypatch, failure):
    h = harness
    checkpoints = []
    def checkpoint():
        checkpoints.append(1)
        if failure == "cancelled" and any((tmp_path / "screph_agent_handoff/v2/desktop_prompts").glob("*.md")):
            raise RuntimeError("cancelled")
    if failure == "missing_app":
        def missing(*_):
            raise FileNotFoundError("no URI handler")
        monkeypatch.setattr(desktop.os, "startfile", missing)
    with pytest.raises(RuntimeError):
        h.adapter.send_generation_request(tmp_path, h.project, None, checkpoint=checkpoint)
    assert h.adapter.last_session is None and not h.opened
    prompts = list((tmp_path / "screph_agent_handoff/v2/desktop_prompts").glob("*.md"))
    assert len(prompts) == 1
    snapshot = h.store.delivery_snapshot(prompts[0].stem)
    assert snapshot["delivery"]["state"] == "failed"
    assert "transport_accepted" not in {e["kind"] for e in snapshot["evidence"]}


@pytest.mark.parametrize("blocked", ["opencodex", "disabled", "editor"])
def test_unsupported_route_and_busy_editor_fail_before_preparation(tmp_path, harness, monkeypatch, blocked):
    h = harness
    if blocked == "opencodex":
        h.settings.set_setting("codex_agent.source", "opencodex")
    elif blocked == "disabled":
        h.settings.set_setting("codex_cli.enabled", False)
    else:
        from ide_interaction.codegen import agent_runtime
        monkeypatch.setattr(agent_runtime, "list_codegen_instances", lambda **_: [object()])
    with pytest.raises(CodexRuntimeError):
        h.adapter.send_generation_request(tmp_path, h.project, None)
    assert not h.opened and not (tmp_path / "screph_agent_handoff").exists()


def test_metered_execution_cannot_escape_into_desktop(tmp_path, harness, monkeypatch):
    from llm.core import execution_policy
    def reject(_):
        raise RuntimeError("cannot meter external UI")
    monkeypatch.setattr(execution_policy, "execution_policy_for_dispatch",
                        lambda: SimpleNamespace(require_metered_execution=reject))
    with pytest.raises(RuntimeError, match="cannot meter"):
        harness.adapter.open(tmp_path)
    assert not harness.opened


def test_explicit_managed_options_are_not_silently_ignored(tmp_path, harness):
    with pytest.raises(CodexRuntimeError) as error:
        harness.adapter.send_generation_request(tmp_path, harness.project, None, model="specific-model")
    assert error.value.code == "desktop_session_options_unsupported" and not harness.opened


def test_preference_change_during_preparation_does_not_reroute_admitted_task(tmp_path, harness):
    checks = []
    def checkpoint():
        checks.append(1)
        if len(checks) == 2:
            harness.settings.set_setting(USE_DESKTOP_KEY, False)
            harness.settings.set_setting("codex_agent.source", "opencodex")
    harness.adapter.send_generation_request(tmp_path, harness.project, None, checkpoint=checkpoint)
    assert len(harness.opened) == 1 and harness.adapter.last_presentation == "desktop"


def test_authoring_lab_restores_desktop_preference_after_managed_qualification():
    from application_test_lab.authoring_cycle.native_agent import NativeAuthoringAgent
    settings = Settings()
    execution = SimpleNamespace(selector=SimpleNamespace(settings_manager=settings), cancel_requested=False)
    agent = NativeAuthoringAgent(execution)
    assert not use_desktop_ui(settings)
    agent.close()
    assert use_desktop_ui(settings)


def test_turning_off_desktop_reopens_custom_session_without_launching_gui_or_terminal(tmp_path, harness, monkeypatch):
    from ide_interaction import codex_session
    h = harness
    h.settings.set_setting(USE_DESKTOP_KEY, False)
    monkeypatch.setattr(codex_session, "sessions", lambda: [SimpleNamespace(workspace=tmp_path)])
    assert h.adapter.resume(tmp_path)
    assert h.adapter.last_presentation == "custom" and not h.opened
    monkeypatch.setattr(codex_session, "sessions", lambda: [])
    with pytest.raises(CodexRuntimeError) as error:
        h.adapter.open(tmp_path)
    assert error.value.code == "coding_session_missing"


def test_prompt_retention_is_scoped_to_delivery_and_workspace(tmp_path):
    from ide_interaction.agent_handoff_v2.retention import AgentHandoffRetentionManager
    from ide_interaction.agent_handoff_v2.errors import InvalidContractError
    row = {"delivery_id": "test-id", "adapter_profile_id": "codex_desktop",
           "materialization_plan_json": json.dumps({"workspace": str(tmp_path)})}
    prompt = tmp_path / "screph_agent_handoff/v2/desktop_prompts/test-id.md"
    evidence = [{"summary_json": json.dumps({"request_path": str(prompt)})}]
    assert AgentHandoffRetentionManager._transport_artifacts_for_delivery(row, evidence) == (prompt,)
    evidence[0]["summary_json"] = json.dumps({"request_path": str(tmp_path / "elsewhere/test-id.md")})
    with pytest.raises(InvalidContractError):
        AgentHandoffRetentionManager._transport_artifacts_for_delivery(row, evidence)


def test_desktop_widget_persists_choice_and_reverts_rejected_save(qtbot, monkeypatch):
    from PySide6.QtCore import Qt
    from llm.ui import codex_connection as ui
    from llm.ui.codex_model_picker import CodexCodingModelPicker
    from tests.test_opencodex_ui import AccountCard
    from runtime.dependencies import codex_widget
    settings = Settings()
    monkeypatch.setattr(ui, "ChatGPTConnectionCard", AccountCard)
    monkeypatch.setattr(codex_widget, "discover_installation",
                        lambda *_args, **_kw: codex_widget.CodexDiscovery())
    card = ui.CodexConnectionCard(settings)
    picker = CodexCodingModelPicker(settings)
    card.connection_changed.connect(picker.refresh)
    qtbot.addWidget(card)
    qtbot.addWidget(picker)
    card.show()
    qtbot.waitUntil(lambda: not card.runtime_card.controller.jobs.is_running)
    assert card.execution_options.isHidden() and card.desktop_notice.isVisible()
    assert "модель выбирается в Codex" in card.desktop_notice.text()
    assert "отправлять там вручную" in card.desktop_notice.text()
    assert "автоматически в Screph не возвращаются" in card.desktop_notice.text()
    opened = []
    monkeypatch.setattr(desktop.os, "startfile", lambda *args: opened.append(args))
    qtbot.mouseClick(card.execution_toggle, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(card.desktop_settings, Qt.MouseButton.LeftButton)
    assert opened == [("codex://settings", "open")]
    assert card.desktop_ui.isChecked() and not picker.isEnabled()
    qtbot.mouseClick(card.desktop_ui, Qt.MouseButton.LeftButton)
    assert not use_desktop_ui(settings) and picker.isEnabled()
    assert card.desktop_notice.isHidden()
    qtbot.mouseClick(card.desktop_ui, Qt.MouseButton.LeftButton)
    assert use_desktop_ui(settings) and not picker.isEnabled()
    assert card.desktop_notice.isVisible()
    qtbot.mouseClick(card.execution_toggle, Qt.MouseButton.LeftButton)
    assert card.execution_options.isHidden() and card.desktop_notice.isVisible()
    card.retranslate_ui()
    assert card.desktop_notice.isVisible() and card.desktop_notice.accessibleName()
    qtbot.mouseClick(card.execution_toggle, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(card.desktop_ui, Qt.MouseButton.LeftButton)
    card.retranslate_ui()
    assert not card.desktop_ui.isChecked()
    monkeypatch.setattr(settings, "set_setting", lambda *_: False)
    qtbot.mouseClick(card.desktop_ui, Qt.MouseButton.LeftButton)
    assert not card.desktop_ui.isChecked() and not use_desktop_ui(settings)
    assert card.desktop_notice.isHidden()


def test_desktop_dispatch_keeps_draft_status_and_does_not_open_custom_dialog(qtbot, tmp_path, harness, monkeypatch):
    from screen_selector.selector.application import code_tool_service
    from ide_interaction import codex_session_ui
    from tests.test_code_tool_handoff_status import _handler
    handler = _handler(qtbot)
    def unexpected_dialog(*_):
        raise AssertionError("Desktop dispatch must not open the custom session UI")
    monkeypatch.setattr(codex_session_ui, "show_coding_session", unexpected_dialog)
    code_tool_service._schedule_native_codex_generation(handler, harness.adapter.send_generation_request,
                                                       tmp_path, harness.project, None)
    qtbot.waitUntil(lambda: not handler._codex_cli_dispatch_pending, timeout=10000)
    assert handler._last_code_tool_dispatch_result.code == "desktop_draft_opened"
    assert len(harness.opened) == 1


def test_desktop_selection_preserves_roi_handoff_and_opens_only_desktop(qtbot, tmp_path, harness, monkeypatch):
    from PySide6.QtGui import QColor, QPixmap
    from ide_interaction.codex_cli import SaveAreaToCodexCLI
    from ide_interaction import codex_session_ui
    from screen_selector.selector.application.selection_ide_handoff_service import SelectionIdeHandoffService
    from tests.test_ide_selection_handoff_status import _window, _settle

    harness.settings.set_setting("ide.send_to_ide_enabled", True)
    harness.settings.set_setting("ide.selected_ide", "codex_cli")
    window, element, _ = _window(qtbot, tmp_path, settings=harness.settings)
    pixmap = QPixmap(100, 100)
    pixmap.fill(QColor("red"))
    window.canvas_controller.base_pixmap = pixmap
    sender = SaveAreaToCodexCLI(harness.settings)
    service = SelectionIdeHandoffService(window, sender_factories={"codex_cli": lambda: sender})
    def unexpected_dialog(*_):
        raise AssertionError("A Desktop ROI must not open the custom session UI")
    monkeypatch.setattr(codex_session_ui, "show_coding_session", unexpected_dialog)
    service.handle_element_created(element.id)
    service.handle_annotation_updated(element.id, element.description_human)
    _settle(qtbot, service)
    assert len(harness.opened) == 1 and sender.last_presentation == "desktop"
    assert "Codex Desktop" in window.statusBar().currentMessage()
    assert "Send" in window.statusBar().currentMessage()
    snapshot = harness.store.delivery_snapshot(sender.last_request_path.stem)
    assert snapshot["delivery"]["state"] == "adapter_accepted"
