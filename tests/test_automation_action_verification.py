from types import SimpleNamespace

import pytest

from screph_input.actuation import ActuationMode, RecordingGuiActuator
from screph_input.session import GuiAutomationCancelled
from automation_runtime.manager_gui.gui_automation.verification import ActionStatus, run_verified_action


def bot(mode=ActuationMode.LIVE):
    return SimpleNamespace(actuation_mode=mode, _actuator=RecordingGuiActuator(),
                           session=SimpleNamespace(raise_if_cancelled=lambda: None), wait=lambda _seconds: None)


@pytest.mark.parametrize("mode, expected, calls", [
    (ActuationMode.DISABLED, ActionStatus.NOT_PERFORMED, 0),
    (ActuationMode.RECORD, ActionStatus.NOT_PERFORMED, 1),
    (ActuationMode.LIVE, ActionStatus.CONFIRMED, 1),
])
def test_observed_success_is_distinct_from_recorded_or_disabled(mode, expected, calls):
    actions, observations = [], []
    result = run_verified_action(bot(mode), lambda: actions.append("once"), lambda: observations.append("seen") or True)
    assert result.status is expected
    assert bool(result) is (expected is ActionStatus.CONFIRMED)
    assert len(actions) == calls
    assert len(observations) == int(mode is ActuationMode.LIVE)


def test_missing_postcondition_does_not_retry_input():
    calls = []
    result = run_verified_action(bot(), lambda: calls.append(1), lambda: False, timeout=0)
    assert result.status is ActionStatus.UNCONFIRMED
    assert not result
    assert calls == [1]


@pytest.mark.parametrize("error, expected", [(RuntimeError("lost ACK"), ActionStatus.UNKNOWN),
                                             (GuiAutomationCancelled("stop"), ActionStatus.CANCELLED)])
def test_partial_failure_never_repeats_action(error, expected):
    calls = []

    def action():
        calls.append(1)
        raise error

    result = run_verified_action(bot(), action, lambda: pytest.fail("must not observe after failed dispatch"))
    assert result.status is expected
    assert calls == [1]


def test_dispatch_alone_is_not_confirmation():
    result = run_verified_action(bot(), lambda: None)
    assert result.status is ActionStatus.SENT
    assert not result.confirmed


def test_common_functions_use_the_recording_controller_without_live_initialization(monkeypatch):
    from automation_runtime import press_key
    from screph_input import input_controller
    monkeypatch.setattr(input_controller, "create_gui_actuator", lambda *_a: pytest.fail("global live actuator created"))
    controller = bot(ActuationMode.RECORD)
    result = run_verified_action(controller, lambda: press_key("enter"))
    assert result.status is ActionStatus.RECORDED
    assert [record.action for record in controller._actuator.records] == ["press_key"]


def test_unmet_action_precondition_does_not_check_postcondition():
    result = run_verified_action(bot(), lambda: False, lambda: pytest.fail("action was not performed"))
    assert result.status is ActionStatus.NOT_PERFORMED


def test_failed_precondition_in_record_mode_does_not_claim_a_recorded_action():
    result = run_verified_action(bot(ActuationMode.RECORD), lambda: False)
    assert result.status is ActionStatus.NOT_PERFORMED


def test_recorded_hotkey_is_recognized_despite_no_live_input():
    from automation_runtime import press_hotkey
    controller = bot(ActuationMode.RECORD)
    result = run_verified_action(controller, lambda: press_hotkey("ctrl", "a"))
    assert result.status is ActionStatus.RECORDED
    assert controller._actuator.records[0].action == "press_hotkey"


def test_bad_verification_parameters_are_rejected_before_input():
    with pytest.raises(ValueError):
        run_verified_action(bot(), lambda: pytest.fail("invalid timeout"), timeout=float("nan"))
