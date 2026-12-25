"""A modifier click holds the modifier for MODIFIER_SETTLE_S before the button goes down; a plain click
does not wait. An application can take a Ctrl+click whose Ctrl went down in the same instant as the button as a
plain click."""
import pytest

from screph_input.input_devices import protocol
from screph_input.input_devices.capabilities import MODIFIER_RELEASE_S, MODIFIER_SETTLE_S
from tests.test_automation_input_actions import input_owner, fast_typing  # noqa: F401 (fixture)


def timeline(monkeypatch, owner, device):
    """Device events with every wait of the action owner in between, as ('wait', seconds)."""
    fast_typing(monkeypatch, owner, device)
    monkeypatch.setattr(owner, "_wait", lambda seconds: (device.events.append(('wait', seconds)), owner._check()))
    device.cursor = (10, 20)


def between_last_key_and_button(device):
    events = [e for e in device.events if isinstance(e, tuple)]
    press = next(i for i, e in enumerate(events) if e[0] == protocol.FLAG_MOUSEPRESS)
    keys = [i for i, e in enumerate(events[:press]) if e[0] == protocol.FLAG_KEYPRESS]
    return events[keys[-1] + 1:press] if keys else None, events[:press]


@pytest.mark.parametrize('modifiers', [('CTRL',), ('CTRL', 'SHIFT')])
def test_modifier_settles_before_the_button(input_owner, monkeypatch, modifiers):
    owner, device, _ = input_owner
    timeline(monkeypatch, owner, device)
    owner.click_in_area((10, 20, 1, 1), move=False, pause_before=0, pause_after=0, modifiers=modifiers)
    gap, _ = between_last_key_and_button(device)
    assert sum(e[1] for e in gap if e[0] == 'wait') >= MODIFIER_SETTLE_S


def test_plain_click_has_no_settle_wait(input_owner, monkeypatch):
    owner, device, _ = input_owner
    timeline(monkeypatch, owner, device)
    owner.click_in_area((10, 20, 1, 1), move=False, pause_before=0, pause_after=0)
    gap, before = between_last_key_and_button(device)
    assert gap is None
    assert not [e for e in before if e[0] == 'wait' and e[1] == MODIFIER_SETTLE_S]


def test_modifier_stays_held_after_the_button_release(input_owner, monkeypatch):
    owner, device, _ = input_owner
    timeline(monkeypatch, owner, device)
    owner.click_in_area((10, 20, 1, 1), move=False, pause_before=0, pause_after=0, modifiers=('CTRL',))
    events = [e for e in device.events if isinstance(e, tuple)]
    up = next(i for i, e in enumerate(events) if e[0] == protocol.FLAG_MOUSERELEASE)
    key_up = next(i for i, e in enumerate(events) if e[0] == protocol.FLAG_KEYRELEASE)
    assert sum(e[1] for e in events[up + 1:key_up] if e[0] == 'wait') >= MODIFIER_RELEASE_S
