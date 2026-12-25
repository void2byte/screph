"""Use the current, unheld device for an owner's observed focus interaction while paused."""
import time

from screph_input.input_devices import desktop
from .pause import InputMotionInterrupted


def restore_focus_sequence(actions, device):
    pause = actions._safety.pause
    callback = pause.focus_sequence
    if callback is None or device is None:
        return
    status = pause.status()
    if status['phase'] != 'restoring_focus':
        return
    activity, held = desktop.input_activity()
    now = time.monotonic()
    if held or not hasattr(actions, '_focus_quiet_since') or activity != getattr(actions, '_focus_activity', None):
        actions._focus_activity, actions._focus_quiet_since = activity, now
        return
    if now - actions._focus_quiet_since < pause.QUIET_SECONDS:
        return
    if getattr(device, '_pressed_keys', ()) or getattr(device, '_pressed_mouse_buttons', ()):
        return
    actions._focus_quiet_since = now
    claim = pause.begin_focus_sequence()
    if claim is None:
        return
    callback, target, original = claim
    pressed = False

    def check():
        actions._check()
        if desktop.focus_controls_held():
            pause.request('user_takeover')
        if pause.requested.is_set():
            raise InputMotionInterrupted('Focus interaction interrupted by operator pause')
        if getattr(device, '_pressed_mouse_buttons', ()) or getattr(device, '_pressed_keys', ()):
            raise RuntimeError('Input owner has a held device control during focus interaction')

    def move(point, validate):
        check()
        validate()
        check()
        if not actions._prepared:
            actions._prepare(device, actions._owned_settings)
        device.validate_target(*point)
        with pause.cursor_motion():
            device.move_to(*point)

    def click(point, validate):
        nonlocal pressed
        check()
        if pressed:
            raise RuntimeError('Only one focus click is allowed')
        actions._require_cursor_at(device, point, 'stationary focus click')
        validate()
        actions._require_cursor_at(device, point, 'stationary focus click')
        check()
        pressed = True
        try:
            device.mouse_down('left')
            actions._safety.wait(.035, cancel_event=actions._cancel)
        finally:
            device.mouse_up('left')

    try:
        callback(move, click, check)
    except InputMotionInterrupted:
        # A regular focus request is also cooperative. The outer checkpoint
        # retains the pause and re-observes after quiet with no held control.
        if not pause.requested.is_set():
            raise
    finally:
        pause.end_focus_sequence(original, target is None or desktop.foreground_identity() == target)
