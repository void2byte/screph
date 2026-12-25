"""Real Qt dialogs remain owner-validated through the programmatic surface."""
from dataclasses import replace
import json

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QTimer, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QLabel, QLineEdit,
    QColorDialog, QFileDialog, QFontDialog, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QTextEdit, QVBoxLayout,
)

from ai_agent.adapters.dialogs import DialogsAgentAdapter, dialog_specs
from ai_agent.contracts import ActionRequest, ActionStatus, AgentContextSnapshot
from ui_common.agent_dialogs import DialogAccessError, install_agent_dialogs
from ui_common.non_blocking_dialogs import show_non_blocking_dialog
from tests.test_ai_agent_element_commands import commands  # noqa: F401


@pytest.fixture
def registry(qapp):
    return install_agent_dialogs(qapp)


def inspect(registry, dialog):
    return next(row for row in registry.list_dialogs()["dialogs"]
                if row["dialog_id"] == registry._ids[dialog])


def click_action(snapshot, role="AcceptRole"):
    return next(row["action_id"] for row in snapshot["actions"] if row.get("role") == role)


def wait_dispatched(qtbot, registry, receipt):
    qtbot.waitUntil(lambda: registry.operation_status(receipt["operation_id"])["state"] not in {"scheduled", "dispatching"})
    return registry.operation_status(receipt["operation_id"])


def test_message_box_metadata_actual_roles_and_nonblocking_lifecycle(registry, qtbot):
    box = QMessageBox(QMessageBox.Icon.Warning, "Attention", "Proceed?",
                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    box.setInformativeText("Detailed choice")
    box.setDetailedText("Additional facts")
    finished = []
    show_non_blocking_dialog(box, on_finished=finished.append)
    snapshot = inspect(registry, box)
    assert snapshot["text"] == "Proceed?" and snapshot["informative_text"] == "Detailed choice"
    assert snapshot["detailed_text"] == "Additional facts"
    assert {row.get("role") for row in snapshot["actions"]} >= {"YesRole", "NoRole"}
    action = click_action(snapshot, "NoRole")
    receipt = registry.respond(snapshot["dialog_id"], snapshot["revision"], action)
    assert receipt["state"] == "scheduled" and not receipt["dispatched"]
    with pytest.raises(DialogAccessError, match="response_pending"):
        registry.respond(snapshot["dialog_id"], snapshot["revision"], action)
    status = wait_dispatched(qtbot, registry, receipt)
    assert status["state"] == "dispatched" and status["dialog_closed"]
    assert status["domain_success"] is None and finished


def test_real_validation_keeps_dialog_open_and_never_calls_accept_directly(registry, qtbot):
    dialog = QDialog()
    qtbot.addWidget(dialog)
    layout = QVBoxLayout(dialog)
    label = QLabel("Validation required")
    layout.addWidget(label)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    layout.addWidget(buttons)
    rejected = []
    buttons.rejected.connect(dialog.reject)
    dialog.rejected.connect(lambda: rejected.append(True))
    validation = []
    buttons.accepted.connect(lambda: validation.append("blocked by validator"))
    dialog.show()
    snapshot = inspect(registry, dialog)
    assert "reject" not in {row["action_id"] for row in snapshot["actions"]}
    receipt = registry.respond(snapshot["dialog_id"], snapshot["revision"], click_action(snapshot))
    status = wait_dispatched(qtbot, registry, receipt)
    assert validation and status["dialog_state"] == "still_open" and not rejected
    with pytest.raises(DialogAccessError, match="stale_revision"):
        registry.respond(snapshot["dialog_id"], snapshot["revision"], click_action(snapshot))
    snapshot = inspect(registry, dialog)
    receipt = registry.respond(snapshot["dialog_id"], snapshot["revision"], click_action(snapshot, "RejectRole"))
    assert wait_dispatched(qtbot, registry, receipt)["dialog_closed"] and rejected


@pytest.mark.parametrize("change", ["title", "disabled", "destroyed"])
def test_queued_response_rechecks_revision_and_lifetime(registry, qtbot, change):
    box = QMessageBox(QMessageBox.Icon.Information, "Original", "Text", QMessageBox.StandardButton.Ok)
    if change != "destroyed":
        qtbot.addWidget(box)
    box.show()
    snapshot = inspect(registry, box)
    receipt = registry.respond(snapshot["dialog_id"], snapshot["revision"], click_action(snapshot))
    if change == "title":
        box.setWindowTitle("Changed")
    elif change == "disabled":
        box.button(QMessageBox.StandardButton.Ok).setEnabled(False)
    else:
        box.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    status = wait_dispatched(qtbot, registry, receipt)
    assert status["state"] == "blocked" and not status["dispatched"]


def test_common_fields_are_typed_and_password_getter_is_never_read(registry, qtbot):
    dialog = QDialog()
    qtbot.addWidget(dialog)
    layout = QVBoxLayout(dialog)
    text, secret = QLineEdit("initial"), QLineEdit("top secret")
    text.setObjectName("name")
    secret.setObjectName("password")
    secret.setEchoMode(QLineEdit.EchoMode.Password)
    def forbidden():
        raise AssertionError("Password contents must never be read")
    secret.text = forbidden
    combo, check, spin = QComboBox(), QCheckBox("Remember"), QSpinBox()
    combo.addItems(["one", "two"])
    spin.setRange(2, 10)
    for widget in (text, secret, combo, check, spin):
        layout.addWidget(widget)
    dialog.show()
    snapshot = inspect(registry, dialog)
    assert "top secret" not in json.dumps(snapshot)
    password = next(field for field in snapshot["fields"] if field["object_name"] == "password")
    assert password["secret"] and password["value_redacted"] and "value" not in password
    fields = {registry._control_id(text): "new value", registry._control_id(combo): 1,
              registry._control_id(check): True, registry._control_id(spin): 7}
    with pytest.raises(DialogAccessError, match="field_value_invalid"):
        registry.respond(snapshot["dialog_id"], snapshot["revision"], "set_fields",
                         {registry._control_id(spin): True})
    receipt = registry.respond(snapshot["dialog_id"], snapshot["revision"], "set_fields", fields)
    status = wait_dispatched(qtbot, registry, receipt)
    assert status["state"] == "dispatched" and status["dialog_state"] == "still_open"
    assert (text.text(), combo.currentIndex(), check.isChecked(), spin.value()) == ("new value", 1, True, 7)
    before = inspect(registry, dialog)
    secret.setText("replacement secret")
    after = inspect(registry, dialog)
    assert before["revision"] != after["revision"]
    assert "replacement secret" not in json.dumps(after)


def test_nested_modal_button_does_not_retain_transport_call(registry, qtbot):
    dialog = QDialog()
    qtbot.addWidget(dialog)
    layout = QVBoxLayout(dialog)
    button = QPushButton("Open modal")
    layout.addWidget(button)
    nested = QMessageBox(QMessageBox.Icon.Question, "Nested", "Continue?", QMessageBox.StandardButton.Ok, dialog)
    button.clicked.connect(nested.exec)
    dialog.show()
    snapshot = inspect(registry, dialog)
    button_id = next(row["action_id"] for row in snapshot["actions"] if row["kind"] == "button")
    receipt = registry.respond(snapshot["dialog_id"], snapshot["revision"], button_id)
    observed = []
    def respond_nested():
        nested_snapshot = inspect(registry, nested)
        observed.append(registry.operation_status(receipt["operation_id"])["state"])
        registry.respond(nested_snapshot["dialog_id"], nested_snapshot["revision"], click_action(nested_snapshot))
    QTimer.singleShot(10, respond_nested)
    status = wait_dispatched(qtbot, registry, receipt)
    assert observed == ["dispatching"] and status["state"] == "dispatched"


def test_adapter_uses_one_use_review_scope(registry, qtbot):
    dialog = QDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    snapshot = inspect(registry, dialog)
    adapter = DialogsAgentAdapter()
    spec = next(item for item in dialog_specs() if item.kind == "dialogs.respond")
    request = ActionRequest(spec.kind, {"dialog_id": snapshot["dialog_id"],
        "expected_revision": snapshot["revision"], "action_id": "reject"},
        AgentContextSnapshot(source="application", competence="application"))
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW
    request = replace(request, confirmed=True, preview_token=preview.preview_token)
    applied = adapter.apply(request, spec)
    assert applied.status is ActionStatus.APPLIED and applied.output_payload["state"] == "scheduled"
    assert adapter.apply(request, spec).status is ActionStatus.BLOCKED
    assert wait_dispatched(qtbot, registry, applied.output_payload)["dialog_closed"]


def test_native_file_picker_uses_actual_qt_filename_and_accept_validation(registry, qtbot, tmp_path):
    path = tmp_path / "available.txt"
    path.write_text("available", encoding="utf-8")
    dialog = QFileDialog(None, "Choose existing file", str(tmp_path))
    dialog.setFileMode(QFileDialog.FileMode.ExistingFile)
    qtbot.addWidget(dialog)
    dialog.show()
    snapshot = inspect(registry, dialog)
    assert QCoreApplication.testAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs)
    assert dialog.testOption(QFileDialog.Option.DontUseNativeDialog)
    filename = next(row for row in snapshot["fields"] if row["object_name"] == "fileNameEdit")
    receipt = registry.respond(snapshot["dialog_id"], snapshot["revision"], "set_fields",
                               {filename["field_id"]: str(path)})
    assert wait_dispatched(qtbot, registry, receipt)["state"] == "dispatched"
    snapshot = inspect(registry, dialog)
    receipt = registry.respond(snapshot["dialog_id"], snapshot["revision"], click_action(snapshot))
    assert wait_dispatched(qtbot, registry, receipt)["dialog_closed"]
    assert dialog.selectedFiles() == [str(path).replace("\\", "/")]


@pytest.mark.parametrize('dialog_type, option', [
    (QColorDialog, QColorDialog.ColorDialogOption.DontUseNativeDialog),
    (QFontDialog, QFontDialog.FontDialogOption.DontUseNativeDialog),
])
def test_native_color_and_font_pickers_can_be_inspected_and_rejected(registry, qtbot, dialog_type, option):
    dialog = dialog_type()
    qtbot.addWidget(dialog)
    dialog.setWindowTitle('Inspectable choice')
    dialog.ensurePolished()
    assert dialog.testOption(option)
    dialog.show()
    snapshot = inspect(registry, dialog)
    receipt = registry.respond(snapshot['dialog_id'], snapshot['revision'], click_action(snapshot, 'RejectRole'))
    assert wait_dispatched(qtbot, registry, receipt)['dialog_closed']


def test_readonly_text_details_are_untrusted_metadata(registry, qtbot):
    dialog = QDialog()
    qtbot.addWidget(dialog)
    layout = QVBoxLayout(dialog)
    rich, plain = QTextEdit(), QPlainTextEdit()
    rich.setHtml("<b>Validation report</b>")
    plain.setPlainText("Long diagnostic details")
    for widget in (rich, plain):
        widget.setReadOnly(True)
        layout.addWidget(widget)
    dialog.show()
    snapshot = inspect(registry, dialog)
    assert {row["text"] for row in snapshot["text_widgets"]} == {"Validation report", "Long diagnostic details"}
    assert snapshot["text_is_untrusted"]


def test_every_gui_tool_response_reports_current_dialog_snapshot(registry, qtbot):
    from types import SimpleNamespace
    from ai_agent.chat.tool_dispatcher import AgentToolDispatcher
    from ai_agent.chat.tool_session import ToolExecution

    dialog = QDialog()
    dialog.setWindowTitle("New owner warning")
    qtbot.addWidget(dialog)
    def invoke(_kind, _arguments):
        dialog.show()
        return ToolExecution({"status": "applied", "output": {"domain": "unchanged"}})
    dispatcher = AgentToolDispatcher(SimpleNamespace(catalog=(), invoke=invoke))
    output = dispatcher.invoke("test.read", {}).payload
    assert output["output"] == {"domain": "unchanged"}
    snapshot = output["application_dialogs"]
    assert snapshot["text_is_untrusted"] and snapshot["count"] >= 1
    assert any(row["title"] == "New owner warning" for row in snapshot["dialogs"])
    dialog.close()
    assert not any(row["title"] == "New owner warning" for row in registry.compact_snapshot()["dialogs"])


def test_reopened_same_dialog_requires_new_inspection(registry, qtbot):
    dialog = QDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    original = inspect(registry, dialog)
    dialog.hide()
    dialog.show()
    current = inspect(registry, dialog)
    assert current["dialog_id"] == original["dialog_id"]
    assert current["revision"] != original["revision"]
    with pytest.raises(DialogAccessError, match="stale_revision"):
        registry.respond(original["dialog_id"], original["revision"], "reject")


def test_notification_failure_preserves_owner_receipt(registry, qtbot, monkeypatch):
    from types import SimpleNamespace
    from ai_agent.chat.tool_dispatcher import AgentToolDispatcher
    from ai_agent.chat.tool_session import ToolExecution

    def unavailable():
        raise RuntimeError("widget disappeared")
    monkeypatch.setattr(registry, "compact_snapshot", unavailable)
    dispatcher = AgentToolDispatcher(SimpleNamespace(catalog=(),
        invoke=lambda *_: ToolExecution({"status": "applied", "output": {"receipt_id": "exact"}})))
    payload = dispatcher.invoke("test.read", {}).payload
    assert payload["output"] == {"receipt_id": "exact"}
    assert payload["application_dialogs"]["available"] is False


def respond_code(registry, snapshot, action_id, fields=None):
    """The refusal of a response, both when it is requested and when it is prepared for review."""
    arguments = {"dialog_id": snapshot["dialog_id"], "expected_revision": snapshot["revision"],
                 "action_id": action_id, **({"fields": fields} if fields else {})}
    with pytest.raises(DialogAccessError) as refusal:
        registry.respond(**arguments)
    spec = next(item for item in dialog_specs() if item.kind == "dialogs.respond")
    preview = DialogsAgentAdapter().preview(ActionRequest(spec.kind, arguments,
        AgentContextSnapshot(source="application", competence="application")), spec)
    assert preview.status is ActionStatus.BLOCKED
    assert preview.error_code == str(refusal.value)
    return preview.error_code


def test_agent_question_is_visible_but_only_a_person_answers_it(registry, qapp, qtbot, tmp_path):
    from PySide6.QtCore import QObject
    from ai_agent.external.bootstrap import ApplicationControl, _GuiCall
    from ai_agent.ui.user_input_request import AgentUserInputRequest

    popup = AgentUserInputRequest(play_sound=lambda: None)
    qtbot.addWidget(popup)
    answers, cancelled = [], []
    popup.answers_submitted.connect(lambda _token, values: answers.append(values))
    popup.request_cancelled.connect(cancelled.append)
    popup.present("token", [{"id": "scope", "question": "Delete the old frames?"}])
    snapshot = inspect(registry, popup)
    assert snapshot["human_only"] and "1. Delete the old frames?" in snapshot["labels"]
    row = next(row for row in registry.compact_snapshot()["dialogs"] if row["dialog_id"] == snapshot["dialog_id"])
    assert row["human_only"] and all(action["human_only"] for action in row["actions"])
    submit = registry._control_id(popup.submit_button)
    field = {snapshot["fields"][0]["field_id"]: "yes"}
    for action_id, fields in ((submit, field), (submit, None), ("set_fields", field),
                              (registry._control_id(popup.cancel_button), None), ("close", None)):
        assert respond_code(registry, snapshot, action_id, fields) == "dialogs.human_only"
    # A person's typing changes the revision; the refusal still names the real reason.
    popup.findChild(QLineEdit, "agent_user_input_text_scope").setText("no")
    application = QObject()
    application.app = qapp
    (tmp_path / "control").mkdir()
    control = ApplicationControl(application, tmp_path / "control", start_transport=False)
    try:
        call = _GuiCall("screph_app_dialog_respond", {"dialog_id": snapshot["dialog_id"],
            "expected_revision": snapshot["revision"], "action_id": submit})
        control._dispatch(call)
        assert call.result["status"] == "blocked" and call.result["error_code"] == "dialogs.human_only"
        assert "person" in call.result["message"]
    finally:
        control.close()
        qtbot.waitUntil(lambda: control.cleanup_complete, timeout=20000)
    assert popup.isVisible() and not answers and not cancelled
    popup.submit_button.click()
    assert answers == [{"scope": "no"}]


def test_artifact_consent_waits_for_a_person(registry, qtbot):
    from types import MethodType, SimpleNamespace
    from PySide6.QtWidgets import QApplication, QWidget
    from ai_agent.ui.workspace import AgentWorkspaceWindow

    window = QWidget()
    qtbot.addWidget(window)
    window._artifact_consent_dialog_text = lambda _state: "Share the frames?"
    ask = MethodType(AgentWorkspaceWindow._ask_artifact_consent, window)
    codes = []

    def agent_then_person(answer):
        box = QApplication.activeModalWidget()
        try:
            snapshot = inspect(registry, box)
            assert snapshot["human_only"] and snapshot["text"] == "Share the frames?"
            codes.append(respond_code(registry, snapshot, click_action(snapshot, "YesRole")))
        finally:
            box.button(answer).click()

    for answer, granted in ((QMessageBox.StandardButton.No, False), (QMessageBox.StandardButton.Yes, True)):
        QTimer.singleShot(0, lambda answer=answer: agent_then_person(answer))
        assert ask(SimpleNamespace()) is granted
    assert codes == ["dialogs.human_only"] * 2


def test_action_cards_inside_a_dialog_are_answered_by_a_person(registry, commands, qtbot, tmp_path):
    from ai_agent.chat import AgentWorkspaceStateStore, AgentWorkspaceStore
    from ai_agent.ui.subagents import SubagentDetailDialog
    from ai_agent.ui.workspace import AgentWorkspaceWindow

    child = AgentWorkspaceWindow(runtime=commands.runtime, context=commands.context,
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(tmp_path / "state.json"))
    qtbot.addWidget(child)
    viewer = SubagentDetailDialog(None)
    qtbot.addWidget(viewer)
    viewer.show_child(child, "Markup")
    snapshot = inspect(registry, viewer)
    send = registry._control_id(child.views.send_btn)
    own_close = registry._control_id(viewer.buttons.button(QDialogButtonBox.StandardButton.Close))
    marks = {row["action_id"]: row["human_only"] for row in snapshot["actions"]}
    assert not snapshot["human_only"] and marks[send] and not marks[own_close]
    assert snapshot["fields"] and all(field["human_only"] for field in snapshot["fields"])
    assert respond_code(registry, snapshot, send) == "dialogs.human_only"
    assert respond_code(registry, snapshot, "set_fields",
                        {snapshot["fields"][0]["field_id"]: 0}) == "dialogs.human_only"
    receipt = registry.respond(snapshot["dialog_id"], snapshot["revision"], own_close)
    assert wait_dispatched(qtbot, registry, receipt)["dialog_closed"]


@pytest.mark.parametrize("owner", ["dataset_images", "ai_request_image", "trusted_code"])
def test_material_transfer_and_code_trust_are_confirmed_by_a_person(registry, qtbot, owner):
    if owner == "dataset_images":
        from learning_workspace.dataset_assistant.dialog import DatasetAssistantDialog
        dialog = DatasetAssistantDialog()
        dialog.show()
        reserved = registry._control_id(dialog.starts["annotation"])
        rows = {row["action_id"]: row for row in inspect(registry, dialog)["actions"]}
        assert rows[registry._control_id(dialog.apply)]["human_only"]
        assert not rows[registry._control_id(dialog.stop)]["human_only"]
        row, action, fields = rows[reserved], reserved, None
    else:
        from screen_selector.cv.programmable.ui import ProgrammableOperationSettingsWidget
        dialog = QDialog()
        kind = "ai_request" if owner == "ai_request_image" else "python_code"
        editor = ProgrammableOperationSettingsWidget(kind, {}, parent=dialog)
        QVBoxLayout(dialog).addWidget(editor)
        dialog.show()
        control = editor.allow_upload if owner == "ai_request_image" else editor.trusted_code
        reserved = registry._control_id(control)
        row = next(row for row in inspect(registry, dialog)["fields"] if row["field_id"] == reserved)
        action, fields = "set_fields", {reserved: True}
    qtbot.addWidget(dialog)
    snapshot = inspect(registry, dialog)
    assert row["human_only"] and not snapshot["human_only"]
    assert respond_code(registry, snapshot, action, fields) == "dialogs.human_only"
    if fields is not None:
        assert not control.isChecked()
