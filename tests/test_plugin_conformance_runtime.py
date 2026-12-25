"""Conformance facade -> Workbench -> in-process client; no devices or models."""
import pytest
from jsonschema import ValidationError

from application_test_lab.plugin_conformance_runtime import CAPABILITY_ID, TARGET_ID, create_controller
from runtime.control import AckStatus, StaleStateRevisionError
from runtime.workbench import WorkbenchLifecycle
from runtime.workbench.plugin_ports import RuntimeWorkspacePort


def test_counter_facade_changes_only_owned_state_and_rejects_stale_revision(qapp):
    controller = create_controller()
    port = RuntimeWorkspacePort(controller, require_active=lambda: None)
    try:
        before = port.snapshot()
        assert before["target"]["target_id"] == TARGET_ID
        assert before["revision"] == 0
        assert dict(controller.state.control_snapshot.state) == {
            "state": "ready", "counter": 0, "running": False, "preview_only": True}
        actions = port.actions()["actions"]
        assert len(actions) == 1 and actions[0]["action_id"] == "increment"
        assert actions[0]["capability_id"] == CAPABILITY_ID
        assert actions[0]["effect"] == "side_effecting"
        for revision in (0, 1):
            ack = port.submit_action("increment", {}, expected_revision=revision)
            assert ack["status"] == AckStatus.APPLIED.value
            assert ack["revision"] == revision + 1
            assert controller.state.control_snapshot.state["counter"] == revision + 1
        with pytest.raises(StaleStateRevisionError):
            port.submit_action("increment", {}, expected_revision=0)
        assert controller.state.control_snapshot.state["counter"] == 2
        with pytest.raises(ValidationError):
            port.submit_action("increment", {"amount": 99}, expected_revision=2)
        assert controller.state.control_snapshot.state["counter"] == 2
    finally:
        controller.close()
    assert controller.state.lifecycle is WorkbenchLifecycle.CLOSED
    assert controller.state.session is None
    controller.close()
    with pytest.raises(RuntimeError):
        port.snapshot()


def test_each_controller_has_an_independent_counter_and_session():
    first, second = create_controller(), create_controller()
    try:
        assert first.state.session.session_id != second.state.session.session_id
        first.submit_action("increment", {}, expected_revision=0)
        assert first.state.control_snapshot.state["counter"] == 1
        assert second.state.control_snapshot.state["counter"] == 0
    finally:
        first.close()
        second.close()
