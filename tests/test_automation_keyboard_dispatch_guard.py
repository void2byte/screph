from tests.input_safety_test_support import isolated_input_safety
"""Late authority checks use fake input transports and never emit real input."""

import json

import pytest

from screph_input import actuation
from screph_input.input_devices import actions, protocol
from screph_input.input_devices.errors import InputCancelled
from screph_input.session import GuiAutomationCancelled
from tests.test_automation_input_actions import input_owner, fast_typing, pressed


def _invoke(api, operation, guard):
    if operation == "key":
        return api.press_key("a", 0, before_dispatch=guard)
    if operation == "hotkey":
        return api.press_hotkey("ctrl", "a", before_dispatch=guard)
    return api.type_text("ab", typing_speed="fast", error_correction=False,
                         random_pauses=False, before_dispatch=guard)


@pytest.mark.parametrize("operation", ["key", "hotkey", "text"])
def test_guard_type_is_rejected_before_any_input_or_backend_creation(input_owner, monkeypatch, operation):
    owner, device, _ = input_owner
    with pytest.raises(TypeError, match="before_dispatch"):
        _invoke(owner, operation, False)
    assert device.events == []
    live = actuation.LiveGuiActuator()
    monkeypatch.setattr(live, "_input_api", lambda: pytest.fail("created backend before callback validation"))
    with pytest.raises(TypeError, match="before_dispatch"):
        _invoke(live, operation, False)
    recording = actuation.RecordingGuiActuator()
    with pytest.raises(TypeError, match="before_dispatch"):
        _invoke(recording, operation, False)
    assert recording.records == ()
    with pytest.raises(TypeError, match="before_dispatch"):
        _invoke(actuation.DisabledGuiActuator(), operation, False)


@pytest.mark.parametrize("operation", ["key", "hotkey", "text"])
@pytest.mark.parametrize("public_actuator", [False, True])
def test_preparation_can_invalidate_target_and_guard_vetoes_every_down(
    input_owner, monkeypatch, operation, public_actuator,
):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    current = True
    original_initialize = device.initialize
    def prepare_changed_focus():
        nonlocal current
        result = original_initialize()
        current = False
        return result
    monkeypatch.setattr(device, "initialize", prepare_changed_focus)
    def guard():
        assert device.opened
        if not current:
            raise RuntimeError("foreground changed during preparation")
    api = actuation.LiveGuiActuator() if public_actuator else owner
    if public_actuator:
        api._api = owner
    with pytest.raises(RuntimeError, match="foreground changed"):
        _invoke(api, operation, guard)
    assert pressed(device) == []
    assert device.events == ["open", "close"]
    assert not device._pressed_keys
    assert owner._cancel.is_set()


@pytest.mark.parametrize("public_actuator", [False, True])
def test_live_hotkey_keeps_success_boolean_and_checks_immediately_before_chord(input_owner, monkeypatch, public_actuator):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    api = actuation.LiveGuiActuator() if public_actuator else owner
    if public_actuator:
        api._api = owner
    assert _invoke(api, "hotkey", lambda: device.events.append("guard")) is True
    first_down = next(index for index, event in enumerate(device.events)
                      if isinstance(event, tuple) and event[0] == protocol.FLAG_KEYPRESS)
    assert device.events[first_down - 1] == "guard"
    assert device.events.count("guard") == 1
    assert not device._pressed_keys


@pytest.mark.parametrize("veto_at", [1, 2, 3])
def test_humanlike_text_guards_typo_backspace_and_intended_character(input_owner, monkeypatch, veto_at):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    monkeypatch.setattr(actions, "_should_make_typo", lambda: True)
    monkeypatch.setattr(actions, "_get_typo_for_char", lambda _: "x")
    checks = 0
    def guard():
        nonlocal checks
        checks += 1
        if checks == veto_at:
            raise RuntimeError("text target expired")
    with pytest.raises(RuntimeError, match="expired"):
        owner.type_text("a", profile="humanlike", error_correction=True,
                        random_pauses=False, before_dispatch=guard)
    assert checks == veto_at
    assert pressed(device) == [ord("x"), 178][:veto_at - 1]
    assert not device._pressed_keys and not device.opened
    assert device.events[-1] == "close"


def test_exact_text_rechecks_every_character_and_preserves_partial_output(input_owner, monkeypatch):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    checks = []
    def guard():
        checks.append(len(pressed(device)))
        if pressed(device):
            raise RuntimeError("target changed after first character")
    with pytest.raises(RuntimeError, match="first character"):
        owner.type_text("abc", before_dispatch=guard)
    assert checks == [0, 1]
    assert pressed(device) == [ord("a")]
    assert not device._pressed_keys and device.events[-1] == "close"


@pytest.mark.parametrize("operation", ["key", "hotkey", "text"])
def test_guard_requested_cancellation_emits_no_down_and_public_actuator_translates_it(input_owner, operation):
    owner, device, _ = input_owner
    live = actuation.LiveGuiActuator()
    live._api = owner
    with pytest.raises(GuiAutomationCancelled):
        _invoke(live, operation, owner._cancel.set)
    assert device.events == ["open", "close"]
    assert pressed(device) == []
    with pytest.raises(InputCancelled):
        owner.press_key("b")


@pytest.mark.parametrize("operation", ["key", "hotkey", "text"])
def test_recording_guard_runs_once_and_does_not_enter_serialized_record(operation):
    recording = actuation.RecordingGuiActuator()
    checks = []
    result = _invoke(recording, operation, lambda: checks.append("guard"))
    assert checks == ["guard"]
    assert len(recording.records) == 1
    expected = {
        "key": ("press_key", {"key": "a", "delay": 0}),
        "hotkey": ("press_hotkey", {"modifier": "ctrl", "key": "a"}),
        "text": ("type_text", {"text": "ab", "typing_speed": "fast", "error_correction": False,
                               "random_pauses": False, "profile": None}),
    }
    assert (recording.records[0].action, recording.records[0].payload) == expected[operation]
    assert "before_dispatch" not in recording.records[0].payload
    json.dumps(recording.records[0].payload)
    if operation == "hotkey":
        assert result is False
    def reject():
        raise RuntimeError("record target expired")
    with pytest.raises(RuntimeError, match="expired"):
        _invoke(recording, operation, reject)
    assert len(recording.records) == 1


@pytest.mark.parametrize("operation", ["key", "hotkey", "text"])
def test_closed_or_disabled_actuator_does_not_evaluate_guard(operation):
    recording = actuation.RecordingGuiActuator()
    recording.close()
    def guard():
        pytest.fail("closed/disabled actuator evaluated guard")
    with pytest.raises(actuation.GuiActuationError):
        _invoke(recording, operation, guard)
    with pytest.raises(actuation.GuiActuationDisabled):
        _invoke(actuation.DisabledGuiActuator(), operation, guard)
