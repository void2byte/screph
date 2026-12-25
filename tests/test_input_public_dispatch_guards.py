"""Public generated-program helpers retain the actuator's late target checks."""

import pytest

import automation_runtime as runtime
from screph_input import actuation
from screph_input.session import GuiAutomationCancelled
from tests.input_safety_test_support import isolated_input_safety
from tests.test_automation_input_actions import input_owner, fast_typing, pressed


def invoke(operation, guard):
    if operation == "move":
        return runtime.move_to(10, 20, before_dispatch=guard)
    if operation == "key":
        return runtime.press_key("a", delay=0, before_dispatch=guard)
    if operation == "hotkey":
        return runtime.press_hotkey("ctrl", "a", before_dispatch=guard)
    return runtime.type_text("ab", before_dispatch=guard)


@pytest.mark.parametrize("operation", ["move", "key", "hotkey", "text"])
def test_public_guard_veto_after_device_preparation_prevents_effect(
    input_owner, monkeypatch, operation,
):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    live = actuation.LiveGuiActuator()
    live._api = owner

    def reject_changed_target():
        assert device.opened
        raise RuntimeError("target changed during preparation")

    with actuation.gui_actuator_scope(live):
        with pytest.raises(RuntimeError, match="target changed"):
            invoke(operation, reject_changed_target)
        with pytest.raises(GuiAutomationCancelled, match="closed"):
            invoke(operation, lambda: pytest.fail("closed action re-entered guard"))
    assert device.events == ["open", "close"]
    assert not pressed(device)


def test_public_text_preserves_partial_output_and_stops_at_changed_target(input_owner, monkeypatch):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    live = actuation.LiveGuiActuator()
    live._api = owner

    def guard():
        if pressed(device):
            raise RuntimeError("field changed after the first character")

    with actuation.gui_actuator_scope(live):
        with pytest.raises(RuntimeError, match="field changed"):
            runtime.type_text("ab", before_dispatch=guard)
    assert pressed(device) == [ord("a")]
    assert device.events[-1] == "close"
    assert not device._pressed_keys


@pytest.mark.parametrize("operation", ["move", "key", "hotkey", "text"])
def test_public_guard_respects_recording_and_disabled_execution(operation):
    recorder = actuation.RecordingGuiActuator()
    checks = []
    with actuation.gui_actuator_scope(recorder):
        invoke(operation, lambda: checks.append("checked"))
    assert checks == ["checked"]
    assert len(recorder.records) == 1
    assert "before_dispatch" not in recorder.records[0].payload
    with actuation.gui_actuator_scope(actuation.DisabledGuiActuator()):
        with pytest.raises(actuation.GuiActuationDisabled):
            invoke(operation, lambda: pytest.fail("disabled input ran the guard"))
