"""A click holds the button for the setting ``click_hold_s``: a press shorter than one frame of the target is lost
(an application on a loaded PC misses 35 ms presses)."""
import pytest

from screph_input.input_devices import actions, protocol
from screph_input.settings import default_input_emulation_settings
from screph_input.settings_specs import CLICK_HOLD_SPEC, InputSettingValidationError
from tests.test_automation_input_actions import fast_typing, input_owner  # noqa: F401 (fixture)

SYSTEM_DOUBLE_CLICK_S = 0.5


def holds(owner, device, monkeypatch, **kwargs):
    fast_typing(monkeypatch, owner, device)
    monkeypatch.setattr(owner, "_wait", lambda seconds: (device.events.append(('wait', seconds)), owner._check()))
    device.cursor = (10, 20)
    owner.click_in_area((10, 20, 1, 1), move=False, pause_before=0, pause_after=0, **kwargs)
    events = [e for e in device.events if isinstance(e, tuple)]
    downs = [i for i, e in enumerate(events) if e[0] == protocol.FLAG_MOUSEPRESS]
    ups = [i for i, e in enumerate(events) if e[0] == protocol.FLAG_MOUSERELEASE]
    waits = lambda a, b: sum(e[1] for e in events[a:b] if e[0] == 'wait')
    return [waits(a, b) for a, b in zip(downs, ups)], [waits(a, b) for a, b in zip(downs, downs[1:])]


def test_a_click_holds_the_button_about_a_tenth_of_a_second(input_owner, monkeypatch):
    owner, device, _ = input_owner
    held, _ = holds(owner, device, monkeypatch)
    default = CLICK_HOLD_SPEC.default_value()
    assert len(held) == 1 and default * .85 <= held[0] <= default * 1.15


def test_a_double_click_stays_inside_the_system_interval(input_owner, monkeypatch):
    owner, device, _ = input_owner
    monkeypatch.setattr(actions.random, 'uniform', lambda low, high: high)
    held, between = holds(owner, device, monkeypatch, clicks=2)
    assert len(held) == 2 and between[0] < SYSTEM_DOUBLE_CLICK_S


def test_the_hold_is_a_setting_with_bounds():
    assert default_input_emulation_settings()["click_hold_s"] == CLICK_HOLD_SPEC.default_value()
    assert actions._click_hold_s({"click_hold_s": 0.05}) <= 0.05 * 1.15
    with pytest.raises(InputSettingValidationError):
        actions._click_hold_s({"click_hold_s": 2})
