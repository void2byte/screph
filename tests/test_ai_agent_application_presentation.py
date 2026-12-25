"""Application owners provide local targets after one authoritative mutation."""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QLabel, QScrollArea, QSpinBox, QVBoxLayout, QWidget

from ai_agent.action_registry import AgentActionRegistry
from ai_agent.contracts import ActionRequest, ActionResult, ActionSpec, ActionStatus, AgentContextSnapshot
from ai_agent.ui.action_presentation import AgentActionPresentationController
from tests.settings_test_double import MutableSettingsTestDouble
from ui_common.action_presentation import ActionPresentationStep


class _Settings(MutableSettingsTestDouble):
    def __init__(self, mode):
        self.values = {"ai_agent.action_display_mode": mode}

    def get_setting(self, key, default=None, *, expected_type=None):
        return self.values.get(key, default)


def _surface(qtbot, *, mode="full"):
    host = QWidget()
    qtbot.addWidget(host)
    field = QSpinBox(host)
    QVBoxLayout(host).addWidget(field)
    host.resize(480, 300)
    host.show()
    qtbot.waitExposed(host)
    workspace = QWidget()
    qtbot.addWidget(workspace)
    registry = AgentActionRegistry()
    registry.register(ActionSpec("application.change_value", "settings", "Change", adapter_key="owner"))
    workspace.runtime = SimpleNamespace(
        settings_manager=_Settings(mode),
        action_router=SimpleNamespace(registry=registry, adapters={}),
    )
    workspace.context = AgentContextSnapshot(source="settings", project_path="project-A")
    workspace.store = SimpleNamespace(session_id="session-A")
    workspace.views = SimpleNamespace(status_label=QLabel("Agent", workspace))
    controller = AgentActionPresentationController(workspace)
    controller.presenter.reduced_motion = True
    return host, field, workspace, controller


def _drain(qtbot):
    drained = []
    QTimer.singleShot(0, lambda: drained.append(True))
    qtbot.waitUntil(lambda: bool(drained))


def test_exact_routed_adapter_describes_applied_field_and_keeps_compact_chat_lifecycle(qtbot):
    host, field, workspace, controller = _surface(qtbot)
    seen, operations, reveals, compact = [], [], [], []
    request = ActionRequest("application.change_value", {"value": 25})
    receipt = ActionResult(ActionStatus.APPLIED, request.kind, "settings")

    def steps(actual_request, actual_receipt):
        assert actual_request is request and actual_receipt is receipt
        assert field.value() == 25
        seen.append(actual_receipt)
        return [ActionPresentationStep(host, lambda: field, "Value: 25",
                                       is_current=lambda: field.value() == 25,
                                       reveal=lambda: reveals.append(True))]

    workspace.runtime.action_router.adapters = {
        "owner": SimpleNamespace(presentation_steps=steps),
        "application": SimpleNamespace(presentation_steps=lambda *_: pytest.fail("Prefix owner")),
    }
    workspace._compact_chat = SimpleNamespace(
        apply_settings=lambda: None,
        present_target=lambda target, **kwargs: compact.append(("target", target, kwargs["generation"])),
        presentation_finished=lambda generation: compact.append(("finished", generation)),
    )

    def operation():
        operations.append(True)
        field.setValue(25)
        return receipt

    assert controller.execute(request, operation) is receipt
    assert operations == [True] and seen == [receipt] and not reveals
    qtbot.waitUntil(lambda: controller.presenter.active)
    assert reveals == [True] and controller.presenter.caption.text() == "Value: 25"
    generation = controller._generation
    assert ("target", field, generation) in compact
    field.setValue(26)
    qtbot.waitUntil(lambda: not controller.active)
    assert ("finished", generation) in compact
    assert operations == [True]


@pytest.mark.parametrize("status, mode", [(ActionStatus.BLOCKED, "full"), (ActionStatus.APPLIED, "quiet")])
def test_blocked_or_quiet_receipt_never_calls_owner_presentation(qtbot, status, mode):
    _host, _field, workspace, controller = _surface(qtbot, mode=mode)
    workspace.runtime.action_router.adapters["owner"] = SimpleNamespace(
        presentation_steps=lambda *_: pytest.fail("Presentation must be omitted"))
    receipt = ActionResult(status, "application.change_value", "settings")
    calls = []
    assert controller.execute(ActionRequest(receipt.kind), lambda: calls.append(True) or receipt) is receipt
    _drain(qtbot)
    assert calls == [True] and not controller.active


@pytest.mark.parametrize("change", ["stop", "session", "project"])
def test_owner_describe_reentrancy_cannot_revive_an_obsolete_presentation(qtbot, change):
    host, field, workspace, controller = _surface(qtbot)
    seen = []
    controller.presenter.step_presented.connect(lambda *_: seen.append(True))

    def steps(*_):
        if change == "stop":
            controller.cancel()
        elif change == "session":
            workspace.store.session_id = "session-B"
        else:
            workspace.context = replace(workspace.context, project_path="project-B")
        return [ActionPresentationStep(host, lambda: field, "Value changed")]

    workspace.runtime.action_router.adapters["owner"] = SimpleNamespace(presentation_steps=steps)
    receipt = ActionResult(ActionStatus.APPLIED, "application.change_value", "settings")
    assert controller.execute(ActionRequest(receipt.kind), lambda: receipt) is receipt
    _drain(qtbot)
    assert not seen and not controller.active


def test_generic_reveal_scrolls_application_field_without_selector(qtbot):
    host, _field, workspace, controller = _surface(qtbot)
    scroll = QScrollArea(host)
    host.layout().addWidget(scroll)
    content = QWidget()
    layout = QVBoxLayout(content)
    for index in range(30):
        layout.addWidget(QLabel(str(index), content))
    field = QSpinBox(content)
    layout.addWidget(field)
    scroll.setWidget(content)
    workspace.runtime.action_router.adapters["owner"] = SimpleNamespace(
        presentation_steps=lambda *_: [ActionPresentationStep(host, lambda: field, "Changed")])
    receipt = ActionResult(ActionStatus.APPLIED, "application.change_value", "settings")
    controller.execute(ActionRequest(receipt.kind), lambda: receipt)
    qtbot.waitUntil(lambda: controller.presenter.active)
    assert scroll.verticalScrollBar().value() > 0
    assert controller.presenter.cursor.target_rect is not None
    controller.cancel()


def test_owner_reveal_stop_cancels_pending_presentation_without_continuation(qtbot):
    host, field, workspace, controller = _surface(qtbot)
    seen, continued = [], []
    controller.presenter.step_presented.connect(lambda *_: seen.append(True))
    workspace.runtime.action_router.adapters["owner"] = SimpleNamespace(
        presentation_steps=lambda *_: [ActionPresentationStep(host, lambda: field, "Changed", reveal=controller.cancel)])
    receipt = ActionResult(ActionStatus.APPLIED, "application.change_value", "settings")
    controller.execute(ActionRequest(receipt.kind), lambda: receipt)
    assert controller.defer_until_idle(lambda: continued.append(True))
    _drain(qtbot)
    assert not seen and not continued and not controller.active


def test_pending_owner_receipt_omits_applied_cue_until_acknowledged(qtbot, monkeypatch):
    host, field, workspace, controller = _surface(qtbot)
    operations, seen = [], []
    controller.presenter.step_presented.connect(lambda *_: seen.append(True))
    receipt = ActionResult(ActionStatus.APPLIED, "application.change_value", "settings",
                           output_payload={"state": "pending", "mutation_applied": False})
    workspace.runtime.action_router.adapters["owner"] = SimpleNamespace(
        presentation_steps=lambda _request, result: None if result.output_payload["state"] == "pending"
        else [ActionPresentationStep(host, lambda: field, "Acknowledged")])
    monkeypatch.setattr(controller, "_surface_steps", lambda *_: pytest.fail("Pending receipt is not a completed mutation"))
    request = ActionRequest(receipt.kind)
    assert controller.execute(request, lambda: operations.append(True) or receipt) is receipt
    _drain(qtbot)
    assert operations == [True] and not seen and not controller.active
    assert not controller._settings_watch.isActive() and controller.presenter.cursor is None
    acknowledged = replace(receipt, output_payload={"state": "completed", "mutation_applied": True})
    assert controller.execute(request, lambda: acknowledged) is acknowledged
    qtbot.waitUntil(lambda: bool(seen))
    assert controller.presenter.caption.text() == "Acknowledged" and operations == [True]
    controller.cancel()


@pytest.mark.parametrize("stop_during_reveal", [False, True])
def test_owner_reveal_restores_temporary_application_view_on_stop(qtbot, stop_during_reveal):
    host, field, workspace, controller = _surface(qtbot)
    host.hide()
    restores = []

    def reveal():
        host.show()
        if stop_during_reveal:
            controller.cancel()
        def restore():
            restores.append(True)
            host.hide()
        return restore

    workspace.runtime.action_router.adapters["owner"] = SimpleNamespace(
        presentation_steps=lambda *_: [ActionPresentationStep(host, lambda: field, "Changed", reveal=reveal)])
    receipt = ActionResult(ActionStatus.APPLIED, "application.change_value", "settings")
    controller.execute(ActionRequest(receipt.kind), lambda: receipt)
    if not stop_during_reveal:
        qtbot.waitUntil(lambda: controller.presenter.active)
        assert host.isVisible()
        controller.cancel()
    _drain(qtbot)
    assert restores == [True] and not host.isVisible() and not controller._restores
    assert not controller.active
