"""Passive observation epochs, proven idle baselines and logical matching."""

import json
import itertools
import subprocess
import sys
import threading
from dataclasses import replace
from unittest.mock import Mock

import pytest

from screen_selector.tray import x11_hotkey_connection as module
from tests.test_x11_hotkey_keymap import map_from_keys, mutate_key, action


ENVIRONMENT = {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":71"}
E, S, R, P, F10, F11, F2 = 10, 11, 12, 13, 14, 15, 16
CTRL, CTRL_R, ALT, SHIFT, ALTGR, CAPS, NUM, SUPER = range(20, 28)
MASTER, POINTER, SOURCE, SECOND_SOURCE = 3, 2, 6, 7
_TIMES = itertools.count(1)


def state(*, base=0, locks=0, group=0, **kwargs):
    return module.NativeState(group=group, locked_group=group, base_mods=base,
                              locked_mods=locks, mods=base | locks,
                              lookup_mods=base | locks, **kwargs)


def symbols(symbol, *, second_group=None):
    def row(value, lock):
        return tuple((value - 32 if ((logical & module.SHIFT) != 0) ^ bool(lock & 1) else value)
                     if ord("a") <= value <= ord("z") else value for logical in range(8))

    return tuple(tuple(row(second_group if group == 1 and second_group is not None else symbol, lock)
                       for lock in range(4)) for group in range(4))


def keymap(*, alt_mask=8, non_latin=False):
    items = ((E, ord("e"), 0), (S, ord("s"), 0), (R, ord("r"), 0), (P, ord("p"), 0),
             (F10, 0xFFC7, 0), (F11, 0xFFC8, 0), (F2, 0xFFBF, 0),
             (CTRL, 0xFFE3, 4), (CTRL_R, 0xFFE4, 4), (ALT, 0xFFE9, alt_mask),
             (SHIFT, 0xFFE1, 1), (ALTGR, 0xFE03, 128), (CAPS, 0xFFE5, 2),
             (NUM, 0xFF7F, 16), (SUPER, 0xFFEB, 64))
    keys = tuple(module.NativeKey(code, mask, symbols(symbol,
                 second_group=0x1000400 + code if non_latin and code in {E, S, R, P} else None))
                 for code, symbol, mask in items)
    return module.NativeKeymap(MASTER, POINTER, frozenset({SOURCE, SECOND_SOURCE}), keys,
                               alt_mask, caps_mask=2, num_mask=16,
                               controls=tuple(module.NativeControls(device)
                                              for device in (MASTER, SOURCE, SECOND_SOURCE)),
                               server_maps=tuple(map_from_keys(keys, device)
                                                 for device in (MASTER, SOURCE, SECOND_SOURCE)))


def press(code, *, source=SOURCE, device=MASTER, repeat=False, time=None):
    return module.NativeEvent("press", device, source, code, module.KEY_REPEAT if repeat else 0,
                              time=next(_TIMES) if time is None else time)


def release(code, *, source=SOURCE, device=MASTER, time=None):
    return module.NativeEvent("release", device, source, code,
                              time=next(_TIMES) if time is None else time)


def changed_state(*, base=0, locks=0, group=0, keycode=0, time=0, event_type=0, **kwargs):
    return module.NativeEvent("state", MASTER, keycode=keycode,
                              state=state(base=base, locks=locks, group=group, **kwargs),
                              time=time, event_type=event_type)


def transition(code, base, *, pressed=True, source=SOURCE, locks=0, group=0):
    raw = press(code, source=source) if pressed else release(code, source=source)
    proof = changed_state(base=base, locks=locks, group=group, keycode=code,
                          time=raw.time, event_type=2 if pressed else 3)
    return raw, proof


class FakeNative:
    def __init__(self, *, mapping=None, baseline=None):
        self.mapping = mapping or keymap()
        self.baseline = baseline or module.NativeBatch(state=state())
        self.idle_batches = []
        self.batches = []
        self.calls = []
        self.closed = False

    def open(self, display):
        self.calls.append(("open", display))

    def prepare(self):
        self.calls.append(("prepare",))
        return self.mapping

    def idle_batch(self, timeout):
        self.calls.append(("idle", timeout))
        return self.idle_batches.pop(0) if self.idle_batches else self.baseline

    def events(self, timeout):
        self.calls.append(("events", timeout))
        return self.batches.pop(0) if self.batches else module.NativeBatch()

    def close(self):
        self.calls.append(("close",))
        self.closed = True

    def queue(self, *events):
        self.batches.append(module.NativeBatch(tuple(events)))


def connection(native=None, bindings=None, *, clock=None):
    native = native or FakeNative()
    result = module.X11HotkeyConnection(worker_process=True, native_factory=lambda: native,
                                       environment=ENVIRONMENT, platform="linux", clock=clock)
    result.open({"settings": "F2"} if bindings is None else bindings)
    return result, native


def assert_failure(code, operation):
    with pytest.raises(module.X11HotkeyError) as error:
        operation()
    assert error.value.code == code
    assert str(error.value) == code


def test_fresh_import_and_construction_do_not_load_qt_keyboard_or_native_libraries():
    script = r'''
import ctypes, json, sys
from unittest.mock import Mock
ctypes.CDLL = Mock(side_effect=AssertionError("native library loaded"))
from screen_selector.tray.x11_hotkey_connection import X11HotkeyConnection
from screen_selector.tray.x11_hotkey_native import NativeX11Hotkeys
from screen_selector.tray.x11_hotkey_keymap import ServerKeymap
connection = X11HotkeyConnection(worker_process=True)
native = NativeX11Hotkeys(worker_process=True)
assert not ctypes.CDLL.called
assert not any(name == "keyboard" or name.startswith("PySide6") for name in sys.modules)
print(json.dumps({"inert": True, "readiness": connection.readiness}))
'''
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"inert": True, "readiness": "closed"}


@pytest.mark.parametrize("environment,platform,code", [
    ({"DISPLAY": ":71", "XDG_SESSION_TYPE": "wayland"}, "linux", "x11_session_unsupported"),
    ({**ENVIRONMENT, "WAYLAND_DISPLAY": "wayland-0"}, "linux", "x11_session_unsupported"),
    ({**ENVIRONMENT, "XWAYLAND_DISPLAY": ":0"}, "linux", "x11_session_unsupported"),
    ({"DISPLAY": ":71"}, "linux", "x11_session_unsupported"),
    ({**ENVIRONMENT, "DISPLAY": "localhost:10.0"}, "linux", "x11_display_unavailable"),
    ({**ENVIRONMENT, "DISPLAY": ""}, "linux", "x11_display_unavailable"),
    (ENVIRONMENT, "win32", "x11_session_unsupported"),
])
def test_unsupported_sessions_refuse_before_native_acquisition(environment, platform, code):
    factory = Mock(side_effect=AssertionError("native acquisition"))
    result = module.X11HotkeyConnection(worker_process=True, native_factory=factory,
                                       environment=environment, platform=platform)
    assert_failure(code, lambda: result.open({"settings": "F2"}))
    factory.assert_not_called()


def test_worker_flag_and_complete_catalog_validation_precede_native_open():
    factory = Mock()
    result = module.X11HotkeyConnection(native_factory=factory, environment=ENVIRONMENT, platform="linux")
    assert_failure("x11_worker_required", lambda: result.open({"settings": "F2"}))
    factory.assert_not_called()
    assert_failure("x11_bindings_invalid", lambda: result.open({"settings": "Ctrl+A"}))
    factory.assert_not_called()


@pytest.mark.parametrize("bindings", [
    {"settings": "Ctrl+A"}, {"settings": "f2"}, {"": "F2"}, {"invalid\nname": "F2"},
    {"a": "F2", "b": "F2"}, {"a" * 65: "F2"}, {1: "F2"}, {"a": None},
])
def test_invalid_replacement_is_atomic_and_old_registration_still_works(bindings):
    result, native = connection()
    previous_calls, epoch = list(native.calls), result.observation_epoch
    assert_failure("x11_bindings_invalid", lambda: result.replace_bindings(bindings))
    assert native.calls == previous_calls
    assert result.observation_epoch == epoch
    native.queue(press(F2))
    assert result.poll(0) == ("settings",)


def test_only_opaque_named_actions_leave_the_observer():
    bindings = {f"action.{index}": shortcut for index, shortcut in enumerate(module.SHORTCUTS)}
    result, native = connection(bindings=bindings)
    native.queue(press(F11))
    assert result.poll(0) == ("action.4",)
    native.queue(release(F11), press(F2))
    assert result.poll(0) == ("action.5",)


@pytest.mark.parametrize("initial", [
    module.NativeBatch(held=frozenset({CTRL}), state=state(base=4)),
    module.NativeBatch(state=state(), settled=False),
])
def test_initial_held_keys_or_snapshot_race_cannot_trigger_until_a_fresh_idle_proof(initial):
    result, native = connection(FakeNative(baseline=initial))
    assert result.readiness == "arming"
    native.idle_batches.append(module.NativeBatch((press(F2), release(F2)),
                                                  held=frozenset({F2}), state=state()))
    assert result.poll(0) == ()
    assert result.readiness == "arming"
    native.idle_batches.append(module.NativeBatch((release(CTRL),), state=state()))
    assert result.poll(0) == ()
    assert result.readiness == "ready"
    native.queue(press(F2))
    assert result.poll(0) == ("settings",)


def test_repeat_and_duplicate_press_activate_only_once_until_real_release():
    result, native = connection()
    native.queue(press(F2), press(F2, repeat=True), press(F2))
    assert result.poll(0) == ("settings",)
    native.queue(press(F2, repeat=True))
    assert result.poll(0) == ()
    native.queue(release(F2), press(F2))
    assert result.poll(0) == ("settings",)


def test_repeat_without_observed_original_press_retires_the_epoch():
    result, native = connection()
    native.queue(press(F2, repeat=True))
    assert_failure("x11_state_unproven", lambda: result.poll(0))
    assert result.readiness == "mapping_changed"
    native.queue(press(F2))
    assert result.poll(0) == ()


def test_repeat_flag_on_release_is_not_a_valid_xi_key_repeat_transition():
    result, native = connection()
    native.queue(press(F2), replace(release(F2), flags=module.KEY_REPEAT))
    assert_failure("x11_state_unproven", lambda: result.poll(0))


def test_same_modifier_on_two_physical_keyboards_survives_one_release():
    result, native = connection(bindings={"record": "Ctrl+Alt+R"})
    native.queue(*transition(CTRL, 4), press(CTRL, source=SECOND_SOURCE), release(CTRL),
                 *transition(ALT, 12), press(R))
    assert result.poll(0) == ("record",)
    native.queue(release(R), *transition(CTRL, 8, pressed=False, source=SECOND_SOURCE), press(R))
    assert result.poll(0) == ()


def test_full_chord_inside_one_batch_requires_press_and_release_state_proofs():
    result, native = connection(bindings={"action": "Alt+F10"})
    native.queue(*transition(ALT, 8), press(F10), release(F10), *transition(ALT, 0, pressed=False))
    assert result.poll(0) == ("action",)


def test_noop_modifier_action_cannot_borrow_the_final_idle_snapshot_for_a_whole_chord():
    now = [0.0]
    result, native = connection(bindings={"action": "Alt+F10"}, clock=lambda: now[0])
    native.queue(press(ALT), press(F10), release(F10), release(ALT))
    assert result.poll(0) == ()
    assert result.readiness == "ready"  # A normal adjacent batch may still contain proof.
    now[0] = module.PROOF_TIMEOUT
    assert_failure("x11_state_unproven", lambda: result.poll(0))
    assert result.readiness == "mapping_changed"


def test_adjacent_batch_state_notification_confirms_one_pending_action_without_repeat():
    result, native = connection(bindings={"action": "Alt+F10"})
    alt, proof = transition(ALT, 8)
    native.queue(alt, press(F10))
    assert result.poll(0) == ()
    native.queue(proof, press(F10, repeat=True))
    assert result.poll(0) == ("action",)
    assert result.poll(0) == ()


def test_state_notification_can_precede_raw_in_an_adjacent_batch_without_inferred_order():
    result, native = connection(bindings={"action": "Alt+F10"})
    alt, proof = transition(ALT, 8)
    native.queue(proof)
    assert result.poll(0) == ()
    native.queue(alt, press(F10))
    assert result.poll(0) == ("action",)


def test_missing_release_proof_also_blocks_a_whole_chord_until_the_next_batch():
    result, native = connection(bindings={"action": "Alt+F10"})
    up, release_proof = transition(ALT, 0, pressed=False)
    native.queue(*transition(ALT, 8), press(F10), release(F10), up)
    assert result.poll(0) == ()
    native.queue(release_proof)
    assert result.poll(0) == ("action",)


def test_same_transition_identity_with_wrong_observed_mask_retires_before_publication():
    result, native = connection(bindings={"action": "Alt+F10"})
    alt = press(ALT)
    native.queue(alt, press(F10), changed_state(base=4, keycode=ALT, time=alt.time, event_type=2))
    assert_failure("x11_state_unproven", lambda: result.poll(0))


@pytest.mark.parametrize("mismatch", ["time", "keycode", "event_type"])
def test_unrelated_state_event_cannot_confirm_a_pending_transition(mismatch):
    now = [0.0]
    result, native = connection(bindings={"action": "Alt+F10"}, clock=lambda: now[0])
    alt, proof = transition(ALT, 8)
    proof = replace(proof, **{mismatch: {"time": alt.time + 1, "keycode": CTRL, "event_type": 3}[mismatch]})
    native.queue(alt, press(F10), proof)
    assert result.poll(0) == ()
    now[0] = module.PROOF_TIMEOUT
    assert_failure("x11_state_unproven", lambda: result.poll(0))


def test_two_slave_release_with_inconsistent_master_state_cannot_trigger():
    result, native = connection(bindings={"action": "Ctrl+Alt+R"})
    native.queue(*transition(CTRL, 4), press(CTRL, source=SECOND_SOURCE))
    assert result.poll(0) == ()
    up = release(CTRL)
    native.queue(up, changed_state(base=0, keycode=CTRL, time=up.time, event_type=3),
                 *transition(ALT, 8), press(R))
    assert_failure("x11_state_unproven", lambda: result.poll(0))


def test_ambiguous_same_millisecond_multislave_transition_identity_fails_closed():
    result, native = connection(bindings={"action": "Ctrl+Alt+R"})
    native.queue(*transition(CTRL, 4), press(CTRL, source=SECOND_SOURCE))
    assert result.poll(0) == ()
    native.queue(release(CTRL, time=500), release(CTRL, source=SECOND_SOURCE, time=500))
    assert_failure("x11_state_unproven", lambda: result.poll(0))


@pytest.mark.parametrize("invalidation", [module.NativeEvent("mapping"),
    module.NativeEvent("controls", SOURCE), changed_state(group=1)])
def test_pending_action_is_cancelled_if_observation_changes_before_the_adjacent_proof(invalidation):
    result, native = connection(bindings={"action": "Alt+F10", "settings": "F2"})
    alt, proof = transition(ALT, 8)
    native.queue(alt, press(F10))
    assert result.poll(0) == ()
    epoch = result.observation_epoch
    if invalidation.kind == "state":
        native.baseline = module.NativeBatch(state=state(group=1))
    native.queue(proof, invalidation)
    assert result.poll(0) == ()
    assert result.observation_epoch > epoch
    assert not result._facts and not result._proofs and not result._pending_actions and not result._held
    native.queue(press(F2))
    assert result.poll(0) == ("settings",)


def test_explicit_replacement_cancels_pending_actions_from_old_generation():
    result, native = connection(bindings={"action": "Alt+F10"})
    alt, proof = transition(ALT, 8)
    native.queue(alt, press(F10))
    assert result.poll(0) == ()
    result.replace_bindings({"new": "F2"})
    native.queue(press(F2))
    assert result.poll(0) == ("new",)


def test_missing_proofs_and_candidate_actions_have_a_finite_memory_budget():
    result, native = connection(bindings={"action": "Alt+F10"})
    native.queue(press(ALT), *(event for _ in range(module.MAX_PENDING_ACTIVATIONS + 1)
                              for event in (press(F10), release(F10))))
    assert_failure("x11_event_budget_exceeded", lambda: result.poll(0))


def test_identical_main_key_on_second_keyboard_is_held_until_both_release():
    result, native = connection()
    native.queue(press(F2), press(F2, source=SECOND_SOURCE), release(F2),
                 press(F2), release(F2, source=SECOND_SOURCE))
    assert result.poll(0) == ("settings",)
    native.queue(release(F2), press(F2, source=SECOND_SOURCE))
    assert result.poll(0) == ("settings",)


def test_altgr_does_not_become_control_alt_even_if_the_map_assigns_both_masks():
    mapping = keymap()
    mapping = replace(mapping, keys=tuple(replace(key, modifier_mask=12) if key.keycode == ALTGR else key
                                          for key in mapping.keys))
    mapping = replace(mapping, server_maps=tuple(map_from_keys(mapping.keys, device)
                                                for device in (MASTER, SOURCE, SECOND_SOURCE)))
    result, native = connection(FakeNative(mapping=mapping), {"record": "Ctrl+Alt+R"})
    native.queue(*transition(ALTGR, 12), press(R))
    assert result.poll(0) == ()
    native.queue(release(R), *transition(ALTGR, 0, pressed=False),
                 *transition(CTRL, 4), *transition(ALT, 12), press(R))
    assert result.poll(0) == ("record",)


def test_caps_and_num_lock_are_checked_and_ignored_without_implied_shift():
    result, native = connection(FakeNative(baseline=module.NativeBatch(state=state(locks=18))),
                                {"record": "Ctrl+Alt+R", "settings": "F2"})
    assert result.readiness == "ready"
    native.queue(*transition(CTRL, 4, locks=18), *transition(ALT, 12, locks=18), press(R))
    assert result.poll(0) == ("record",)
    native.queue(release(R), *transition(CTRL, 8, locks=18, pressed=False),
                 *transition(ALT, 0, locks=18, pressed=False), changed_state(locks=2), press(F2))
    assert result.poll(0) == ("settings",)


def test_actual_alt_modifier_mask_is_used_instead_of_a_fixed_mod1_assumption():
    result, native = connection(FakeNative(mapping=keymap(alt_mask=32)), {"record": "Ctrl+Alt+R"})
    native.queue(*transition(CTRL, 4), *transition(ALT, 36), press(R))
    assert result.poll(0) == ("record",)


def test_verified_latin_fallback_works_after_automatic_rearm_in_nonlatin_group():
    result, native = connection(FakeNative(mapping=keymap(non_latin=True)), {"record": "Ctrl+Alt+R"})
    epoch = result.observation_epoch
    native.baseline = module.NativeBatch(state=state(group=1))
    native.queue(changed_state(group=1))
    assert result.poll(0) == ()
    assert result.observation_epoch > epoch and result.readiness == "ready"
    native.queue(*transition(CTRL, 4, group=1), *transition(ALT, 12, group=1), press(R))
    assert result.poll(0) == ("record",)


def test_active_logical_latin_mapping_precedes_fallback_physical_position():
    mapping = keymap()
    keys = []
    for key in mapping.keys:
        if key.keycode in {E, S}:
            current = ord("s") if key.keycode == E else ord("e")
            key = replace(key, symbols=symbols(ord("e") if key.keycode == E else ord("s"),
                                               second_group=current))
        keys.append(key)
    result, native = connection(FakeNative(mapping=replace(mapping, keys=tuple(keys)),
                                           baseline=module.NativeBatch(state=state(group=1))),
                                {"editor": "Alt+Shift+E"})
    native.queue(*transition(ALT, 8, group=1), *transition(SHIFT, 9, group=1), press(E))
    assert result.poll(0) == ()
    native.queue(release(E), press(S))
    assert result.poll(0) == ("editor",)


@pytest.mark.parametrize("invalidation", [
    module.NativeEvent("hierarchy"), module.NativeEvent("device", MASTER),
])
def test_invalidation_after_matching_press_cancels_entire_batch_and_never_reuses_device_id(invalidation):
    result, native = connection()
    epoch = result.observation_epoch
    native.queue(press(F2), invalidation)
    assert_failure("x11_mapping_changed", lambda: result.poll(0))
    assert result.observation_epoch > epoch
    assert result.last_error == "x11_mapping_changed"
    native.queue(press(F2))
    assert result.poll(0) == ()
    previous_calls = list(native.calls)
    assert_failure("x11_topology_unsupported", lambda: result.replace_bindings({"new-settings": "F2"}))
    assert native.calls == previous_calls


def test_transient_group_change_back_to_original_still_cancels_batch():
    result, native = connection()
    epoch = result.observation_epoch
    native.queue(press(F2), changed_state(group=1), changed_state(group=0))
    assert result.poll(0) == ()
    assert result.observation_epoch > epoch and result.readiness == "ready"


@pytest.mark.parametrize("events", [
    (press(F2), release(R)),
    (press(F2), changed_state(base=4)),
    (press(F2), changed_state(locks=32)),
    (press(F2), module.NativeEvent("state", MASTER,
                                  state=replace(state(), latched_mods=4, mods=4, lookup_mods=4))),
])
def test_unknown_release_source_or_unproven_modifier_state_cancels_candidates(events):
    result, native = connection()
    native.queue(*events)
    assert_failure("x11_state_unproven", lambda: result.poll(0))
    assert result.readiness == "mapping_changed"


def test_other_master_events_do_not_create_another_seat_listener():
    result, native = connection()
    native.queue(press(F2, device=91, source=92))
    assert result.poll(0) == ()


def test_unrecognized_source_retires_identity_before_candidate_publication():
    result, native = connection()
    native.queue(press(F2), press(R, source=999))
    assert_failure("x11_topology_unsupported", lambda: result.poll(0))
    assert_failure("x11_topology_unsupported", lambda: result.replace_bindings({"settings": "F2"}))


def test_shared_num_lock_altgr_bit_is_rejected_instead_of_ignored():
    mapping = keymap()
    mapping = replace(mapping, keys=tuple(replace(key, modifier_mask=16) if key.keycode == ALTGR else key
                                          for key in mapping.keys))
    native = FakeNative(mapping=mapping)
    assert_failure("x11_mapping_unsupported", lambda: connection(native))
    assert native.closed


def test_lock_combination_that_changes_a_catalog_key_is_unsupported():
    mapping = keymap()
    keys = []
    for key in mapping.keys:
        if key.keycode == F2:
            groups = tuple(tuple(tuple(0xFFBE if lock == 2 else symbol for symbol in row)
                                 for lock, row in enumerate(group)) for group in key.symbols)
            key = replace(key, symbols=groups)
        keys.append(key)
    assert_failure("x11_mapping_unsupported", lambda: connection(FakeNative(mapping=replace(mapping, keys=tuple(keys)))))


def test_native_rearm_failure_retires_previous_working_batch():
    result, native = connection()
    native.mapping = replace(native.mapping, master_keyboard=POINTER)
    assert_failure("x11_topology_unsupported", lambda: result.replace_bindings({"new": "F11"}))
    native.queue(press(F2))
    assert result.poll(0) == ()


def test_empty_replacement_mutes_and_nonempty_replacement_gets_new_idle_gate():
    result, native = connection()
    result.replace_bindings({})
    native.queue(press(F2))
    assert result.poll(0) == ()
    assert result.readiness == "muted"
    native.baseline = module.NativeBatch(held=frozenset({F2}), state=state())
    result.replace_bindings({"new": "F2"})
    assert result.readiness == "arming"


def test_wrong_thread_cannot_poll_replace_or_close_native_owner():
    result, native = connection()
    calls = list(native.calls)
    failures = []

    def operations():
        for operation in (lambda: result.poll(0), lambda: result.replace_bindings({}), result.close):
            try:
                operation()
            except module.X11HotkeyError as error:
                failures.append(error.code)

    worker = threading.Thread(target=operations)
    worker.start()
    worker.join(3)
    assert not worker.is_alive()
    assert failures == ["x11_worker_thread_required"] * 3
    assert native.calls == calls
    result.close()
    assert result.readiness == "closed"
    assert native.closed
    assert_failure("x11_connection_closed", lambda: result.poll(0))


def test_native_exceptions_are_reduced_to_finite_diagnostics_without_private_messages():
    result, native = connection()
    native.events = Mock(side_effect=RuntimeError("private keystrokes or native paths"))
    assert_failure("x11_native_failed", lambda: result.poll(0))
    assert result.last_error == "x11_native_failed"


def test_bounded_event_batch_cancels_every_candidate_on_overflow():
    result, native = connection()
    native.queue(*(press(F2) for _ in range(module.MAX_EVENTS + 1)))
    assert_failure("x11_event_budget_exceeded", lambda: result.poll(0))


@pytest.mark.parametrize("device", [MASTER, SOURCE, SECOND_SOURCE])
@pytest.mark.parametrize("bit", [1, 2, 3, 4, 10, 11])
def test_processing_controls_on_any_selected_device_are_explicitly_unsupported(device, bit):
    mapping = keymap()
    controls = tuple(replace(value, enabled=1 << bit) if value.deviceid == device else value
                     for value in mapping.controls)
    native = FakeNative(mapping=replace(mapping, controls=controls))
    assert_failure("x11_controls_unsupported", lambda: connection(native))
    assert native.closed


@pytest.mark.parametrize("field", ["internal_mask", "internal_real_mods", "internal_vmods"])
def test_server_internal_modifiers_are_not_mistaken_for_logical_shortcut_modifiers(field):
    mapping = keymap()
    controls = (replace(mapping.controls[0], **{field: 4}), *mapping.controls[1:])
    assert_failure("x11_controls_unsupported",
                   lambda: connection(FakeNative(mapping=replace(mapping, controls=controls))))


def test_feedback_repeat_and_control_toggle_features_without_processing_filters_are_allowed():
    mapping = keymap()
    safe = sum(1 << bit for bit in (0, 5, 6, 7, 8, 9, 12))
    mapping = replace(mapping, controls=tuple(replace(value, enabled=safe) for value in mapping.controls))
    result, native = connection(FakeNative(mapping=mapping))
    native.queue(press(F2))
    assert result.poll(0) == ("settings",)


@pytest.mark.parametrize("controls", [(), (module.NativeControls(MASTER),),
    (module.NativeControls(MASTER), module.NativeControls(SOURCE), module.NativeControls(SOURCE)),
    (module.NativeControls(MASTER), module.NativeControls(SOURCE), module.NativeControls(99)),
    (module.NativeControls(MASTER, 1 << 13), module.NativeControls(SOURCE), module.NativeControls(SECOND_SOURCE)),
])
def test_missing_duplicate_unknown_or_unrecognized_controls_proof_is_not_admitted(controls):
    assert_failure("x11_controls_unsupported",
                   lambda: connection(FakeNative(mapping=replace(keymap(), controls=controls))))


@pytest.mark.parametrize("kind,device", [("mapping", 0), ("controls", MASTER), ("controls", SOURCE)])
def test_change_at_end_of_batch_discards_actions_and_publishes_a_new_epoch_even_ready_to_ready(kind, device):
    result, native = connection()
    epoch = result.observation_epoch
    preparations = native.calls.count(("prepare",))
    native.queue(press(F2), module.NativeEvent(kind, device))
    assert result.poll(0) == ()
    assert result.readiness == "ready" and result.last_error is None
    assert result.observation_epoch > epoch
    assert native.calls.count(("prepare",)) == preparations + 1
    native.queue(press(F2))
    assert result.poll(0) == ("settings",)


def test_unknown_controls_source_cannot_bypass_invalidation_or_publish_a_candidate():
    result, native = connection()
    native.queue(press(F2), module.NativeEvent("controls", 99))
    assert_failure("x11_topology_unsupported", lambda: result.poll(0))


def test_controls_mutation_is_reread_before_auto_rearm_and_old_candidates_are_discarded():
    result, native = connection()
    controls = tuple(replace(value, enabled=2) if value.deviceid == SOURCE else value
                     for value in native.mapping.controls)
    native.mapping = replace(native.mapping, controls=controls)
    native.queue(press(F2), module.NativeEvent("controls", SOURCE))
    assert_failure("x11_controls_unsupported", lambda: result.poll(0))
    assert not result._pending_actions and not result._held and result.readiness == "mapping_changed"


def test_controls_notification_dominates_already_changed_accessibility_state_in_the_batch():
    result, native = connection()
    native.mapping = replace(native.mapping, controls=tuple(
        replace(value, enabled=8) if value.deviceid == SOURCE else value for value in native.mapping.controls))
    latched = module.NativeEvent("state", MASTER, state=replace(state(), latched_mods=4, mods=4, lookup_mods=4))
    native.queue(press(F2), latched, module.NativeEvent("controls", SOURCE))
    assert_failure("x11_controls_unsupported", lambda: result.poll(0))


@pytest.mark.parametrize("kind,device", [("mapping", 0), ("controls", MASTER), ("controls", SOURCE)])
def test_change_during_initial_idle_fence_requires_next_turn_prepare(kind, device):
    native = FakeNative(baseline=module.NativeBatch((module.NativeEvent(kind, device),), state=state()))
    result, _native = connection(native)
    assert result.readiness == "arming" and result.observation_epoch > 1
    assert native.calls.count(("prepare",)) == 1
    native.baseline = module.NativeBatch(state=state())
    assert result.poll(0) == ()
    assert result.readiness == "ready" and native.calls.count(("prepare",)) == 2


def test_controls_change_during_initial_fence_cannot_arm_using_prechange_controls():
    native = FakeNative(baseline=module.NativeBatch((module.NativeEvent("controls", SOURCE),), state=state()))
    result, _native = connection(native)
    native.mapping = replace(native.mapping, controls=tuple(
        replace(value, enabled=8) if value.deviceid == SOURCE else value for value in native.mapping.controls))
    native.baseline = module.NativeBatch(state=state())
    assert_failure("x11_controls_unsupported", lambda: result.poll(0))


def test_group_change_while_held_clears_old_observation_and_waits_for_stable_idle():
    result, native = connection(bindings={"action": "Alt+Shift+E"})
    native.queue(*transition(ALT, 8), *transition(SHIFT, 9))
    assert result.poll(0) == ()
    epoch = result.observation_epoch
    native.baseline = module.NativeBatch(held=frozenset({ALT, SHIFT}), state=state(base=9, group=1))
    native.queue(press(E), changed_state(base=9, group=1))
    assert result.poll(0) == ()
    assert result.readiness == "arming" and result.observation_epoch > epoch
    assert not result._held and not result._facts and not result._proofs and not result._pending_actions
    assert result.poll(0) == () and result.readiness == "arming"
    native.idle_batches.append(module.NativeBatch((release(E), release(ALT), release(SHIFT)),
                                                  state=state(group=1), settled=False))
    assert result.poll(0) == () and result.readiness == "arming"
    native.baseline = module.NativeBatch(state=state(group=1))
    assert result.poll(0) == () and result.readiness == "ready"
    native.queue(*transition(ALT, 8, group=1), *transition(SHIFT, 9, group=1), press(E))
    assert result.poll(0) == ("action",)


def test_transient_base_or_latched_group_waits_for_a_stable_idle_group():
    result, native = connection()
    native.queue(changed_state(group=1, base_group=1))
    native.baseline = module.NativeBatch(state=replace(state(group=1), locked_group=0, base_group=1))
    assert result.poll(0) == () and result.readiness == "arming"
    native.baseline = module.NativeBatch(state=replace(state(group=1), locked_group=0, latched_group=1))
    assert result.poll(0) == () and result.readiness == "arming"
    native.baseline = module.NativeBatch(state=state(group=1))
    assert result.poll(0) == () and result.readiness == "ready"


def test_auto_rearm_uses_the_actual_new_group_logical_mapping():
    mapping = keymap()
    mapping = replace(mapping, keys=tuple(replace(key, symbols=symbols(
        ord("e") if key.keycode == E else ord("s"),
        second_group=ord("s") if key.keycode == E else ord("e")))
        if key.keycode in {E, S} else key for key in mapping.keys))
    result, native = connection(FakeNative(mapping=mapping), {"action": "Alt+Shift+E"})
    native.baseline = module.NativeBatch(state=state(group=1))
    native.queue(changed_state(group=1))
    assert result.poll(0) == () and result.readiness == "ready"
    native.queue(*transition(ALT, 8, group=1), *transition(SHIFT, 9, group=1), press(E))
    assert result.poll(0) == ()
    native.queue(release(E), press(S))
    assert result.poll(0) == ("action",)


def test_repeated_changes_in_idle_fences_are_bounded_to_one_prepare_per_poll():
    result, native = connection()
    native.baseline = module.NativeBatch((module.NativeEvent("controls", SOURCE),), state=state())
    native.queue(press(F2), module.NativeEvent("mapping"))
    for _ in range(3):
        previous = native.calls.count(("prepare",))
        epoch = result.observation_epoch
        assert result.poll(0) == () and result.readiness == "arming"
        assert native.calls.count(("prepare",)) == previous + 1
        assert result.observation_epoch > epoch
    native.baseline = module.NativeBatch(state=state())
    assert result.poll(0) == () and result.readiness == "ready"


def test_changed_sources_during_bounded_prepare_are_terminal_and_not_silently_adopted():
    result, native = connection()
    sources = frozenset({SOURCE, 99})
    controls = tuple(module.NativeControls(device) for device in (MASTER, *sources))
    native.mapping = replace(native.mapping, sources=sources, controls=controls)
    native.mapping = replace(native.mapping, server_maps=tuple(map_from_keys(native.mapping.keys, device)
                                                               for device in (MASTER, *sources)))
    native.queue(module.NativeEvent("mapping"))
    assert_failure("x11_topology_unsupported", lambda: result.poll(0))


def test_source_only_server_map_mutation_invalidates_candidates_and_pending_proofs_before_recompile():
    result, native = connection(bindings={"record": "Ctrl+Alt+R"})
    ctrl = press(CTRL)
    alt = press(ALT)
    native.queue(ctrl, alt, press(R))
    assert result.poll(0) == () and result._pending_actions
    source = next(mapping for mapping in native.mapping.server_maps if mapping.deviceid == SOURCE)
    source = mutate_key(source, E, actions=(action(0x11, R),) * 8)
    native.mapping = replace(native.mapping, server_maps=tuple(
        source if mapping.deviceid == SOURCE else mapping for mapping in native.mapping.server_maps))
    epoch = result.observation_epoch
    native.queue(changed_state(base=4, keycode=CTRL, time=ctrl.time, event_type=2),
                 changed_state(base=12, keycode=ALT, time=alt.time, event_type=2),
                 module.NativeEvent("mapping", SOURCE))
    assert_failure("x11_mapping_unsupported", lambda: result.poll(0))
    assert result.observation_epoch > epoch
    assert not result._pending_actions and not result._proofs and not result._facts and not result._held


def test_known_source_own_consuming_action_does_not_inherit_master_reachability_or_state():
    mapping = keymap()
    source = next(value for value in mapping.server_maps if value.deviceid == SOURCE)
    source = mutate_key(source, F2, actions=(action(0x0D, 5, 1),) * 12)
    mapping = replace(mapping, server_maps=tuple(source if value.deviceid == SOURCE else value
                                                for value in mapping.server_maps))
    result, native = connection(FakeNative(mapping=mapping))
    native.queue(press(F2))
    assert result.poll(0) == ("settings",)


def test_latin_fallback_never_borrows_the_latin_groups_noaction_slot():
    mapping = keymap(non_latin=True)
    master = next(value for value in mapping.server_maps if value.deviceid == MASTER)
    key = next(key for key in master.keys if key.keycode == R)
    master = mutate_key(master, R, actions=(*key.actions[:2], action(0x0D, 5, 1), *key.actions[3:]))
    mapping = replace(mapping, server_maps=tuple(master if value.deviceid == MASTER else value
                                                for value in mapping.server_maps))
    assert_failure("x11_mapping_unsupported", lambda: connection(FakeNative(mapping=mapping),
                                                                 {"record": "Ctrl+Alt+R"}))


def test_missing_source_server_snapshot_cannot_be_substituted_with_master_admission():
    mapping = keymap()
    mapping = replace(mapping, server_maps=mapping.server_maps[:1])
    assert_failure("x11_mapping_unsupported", lambda: connection(FakeNative(mapping=mapping)))


def test_epoch_exhaustion_cannot_wrap_or_publish_but_still_releases_native_owner():
    result, native = connection()
    result._observation_epoch = module.MAX_OBSERVATION_EPOCH
    native.queue(press(F2), module.NativeEvent("mapping"))
    assert_failure("x11_state_unproven", lambda: result.poll(0))
    assert result.observation_epoch == module.MAX_OBSERVATION_EPOCH
    assert not result._pending_actions and not result._held
    result.close()
    assert native.closed and result.readiness == "closed"


@pytest.mark.parametrize("invalidation", [module.NativeEvent("hierarchy"),
    module.NativeEvent("device", MASTER), module.NativeEvent("device", SOURCE),
    module.NativeEvent("controls", 99), module.NativeEvent("mapping", 99), press(F2, source=99)])
def test_muted_identity_invalidation_is_sticky_even_when_prepare_would_return_same_numeric_ids(invalidation):
    result, native = connection()
    result.replace_bindings({})
    assert result.readiness == "muted"
    native.queue(invalidation)
    code = "x11_mapping_changed" if invalidation.kind in {"hierarchy", "device"} else "x11_topology_unsupported"
    assert_failure(code, lambda: result.poll(0))
    assert result._identity_retired and result.readiness == "mapping_changed"
    previous_calls = list(native.calls)
    assert_failure("x11_topology_unsupported", lambda: result.replace_bindings({"settings": "F2"}))
    assert native.calls == previous_calls
    result.close()
    result.open({"settings": "F2"})  # A new display can prove a new identity.
    native.queue(press(F2))
    assert result.poll(0) == ("settings",)


def test_mapping_and_known_controls_while_muted_are_reread_on_explicit_unmute():
    result, native = connection()
    result.replace_bindings({})
    native.queue(module.NativeEvent("mapping"), module.NativeEvent("controls", SOURCE))
    assert result.poll(0) == () and result.readiness == "muted"
    assert not result._identity_retired
    native.baseline = module.NativeBatch(state=state(group=1))
    result.replace_bindings({"settings": "F2"})
    assert result.readiness == "ready"
    native.queue(press(F2))
    assert result.poll(0) == ("settings",)
